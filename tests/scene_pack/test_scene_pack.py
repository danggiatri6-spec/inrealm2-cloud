import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from packages.scene_pack.inrealm_scene_pack import (
    ScenePackError,
    duplicate_manifest,
    export_pack,
    import_pack,
    validate_asset_bytes,
    validate_manifest,
)


def sample_manifest():
    return {
        "format": "inrealm-scene-pack",
        "formatVersion": 1,
        "scene": {"id": "scene_test", "title": "Test Scene"},
        "content": {
            "models": [{
                "id": "chair",
                "asset": "assets/models/chair.glb",
                "position": [0, 0, 0],
                "rotation": [0, 0, 0, 1],
                "scale": [1, 1, 1],
            }]
        },
    }


def minimal_glb():
    chunk = json.dumps({"asset": {"version": "2.0"}}).encode("utf-8")
    chunk += b" " * ((4 - len(chunk) % 4) % 4)
    total = 12 + 8 + len(chunk)
    return b"glTF" + struct.pack("<II", 2, total) + struct.pack("<II", len(chunk), 0x4E4F534A) + chunk


class ScenePackTests(unittest.TestCase):
    def test_manifest_returns_referenced_assets(self):
        self.assertEqual(validate_manifest(sample_manifest()), {"assets/models/chair.glb"})

    def test_v2_manifest_returns_scene_and_terrain_asset_references(self):
        manifest = {
            "format": "inrealm-scene-pack",
            "formatVersion": 2,
            "scene": {"id": "scene_v2", "title": "Terrain World"},
            "sceneDocument": {
                "version": 2,
                "terrain": {
                    "sizeMeters": 256,
                    "heightRangeMeters": [0, 80],
                    "heightmap": "terrain/heightmap.png",
                    "splatmap": "terrain/splatmap.png",
                    "resolution": 256,
                },
                "water": "water/water.json",
                "environment": {
                    "skySource": "sl-native",
                    "weather": "clear",
                    "timeOfDay": 12,
                    "fogDensity": 0.1,
                },
            },
            "waterDocument": {
                "enabled": True,
                "levelY": 0,
                "shallowColor": "#38c9c0",
                "deepColor": "#06466b",
                "ocean": {
                    "enabled": True,
                    "levelMeters": 0,
                    "shallowColor": "#38c9c0",
                    "deepColor": "#06466b",
                    "waveAmplitude": 0.4,
                    "waveFrequency": 1.2,
                    "horizonFog": True,
                },
                "lakes": [{
                    "id": "lake_1",
                    "center": {"x": 20, "z": 30},
                    "radiusMeters": 12,
                    "elevationMeters": 4,
                    "rippleStrength": 0.2,
                    "boundaryPoints": [
                        {"x": 12, "z": 24},
                        {"x": 28, "z": 20},
                        {"x": 34, "z": 36},
                        {"x": 18, "z": 42},
                    ],
                }],
                "streams": [{
                    "id": "stream_1",
                    "points": [{"x": 0, "z": 0}, {"x": 10, "z": 10}, {"x": 20, "z": 15}],
                    "widthMeters": 3,
                    "flowSpeed": 1.2,
                    "foamIntensity": 0.3,
                }],
            },
        }
        self.assertEqual(
            validate_manifest(manifest),
            {"scene.json", "water/water.json", "terrain/heightmap.png", "terrain/splatmap.png"},
        )
        inconsistent_legacy = json.loads(json.dumps(manifest))
        inconsistent_legacy["waterDocument"]["enabled"] = False
        with self.assertRaises(ScenePackError):
            validate_manifest(inconsistent_legacy)

        invalid_boundary = json.loads(json.dumps(manifest))
        invalid_boundary["waterDocument"]["lakes"][0]["boundaryPoints"][1]["x"] = float("nan")
        with self.assertRaises(ScenePackError):
            validate_manifest(invalid_boundary)

    def test_v2_terrain_png_requires_grayscale_height_and_rgb_splat(self):
        def png(color_type: int) -> bytes:
            return (
                b"\x89PNG\r\n\x1a\n"
                + struct.pack(">I", 13)
                + b"IHDR"
                + struct.pack(">II", 256, 256)
                + bytes([8, color_type, 0, 0, 0])
                + b"\x00\x00\x00\x00"
            )

        validate_asset_bytes("terrain/heightmap.png", png(0), expected_resolution=256)
        validate_asset_bytes("terrain/splatmap.png", png(2), expected_resolution=256)
        with self.assertRaises(ScenePackError):
            validate_asset_bytes("terrain/heightmap.png", png(0), expected_resolution=512)
        with self.assertRaises(ScenePackError):
            validate_asset_bytes("terrain/splatmap.png", png(0))

    def test_v2_scene_json_archive_round_trip(self):
        scene_document = {
            "version": 2,
            "terrain": {
                "sizeMeters": 256,
                "heightRangeMeters": [0, 80],
                "heightmap": "terrain/heightmap.png",
                "splatmap": "terrain/splatmap.png",
                "resolution": 256,
            },
            "water": "water/water.json",
            "environment": {
                "skySource": "sl-native",
                "weather": "clear",
                "timeOfDay": 12,
                "fogDensity": 0.1,
            },
        }
        water_document = {
            "ocean": {
                "enabled": True, "levelMeters": 0,
                "shallowColor": "#38c9c0", "deepColor": "#06466b",
                "waveAmplitude": 0.4, "waveFrequency": 1.2, "horizonFog": True,
            },
            "lakes": [],
            "streams": [],
        }
        manifest = {
            "format": "inrealm-scene-pack",
            "formatVersion": 2,
            "scene": {"id": "scene_v2", "title": "Terrain World"},
            "sceneDocument": scene_document,
            "waterDocument": water_document,
        }
        png = lambda color: (
            b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
            + struct.pack(">II", 256, 256) + bytes([8, color, 0, 0, 0]) + b"\x00\x00\x00\x00"
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "terrain").mkdir()
            (root / "water").mkdir()
            (root / "scene.json").write_text(json.dumps(scene_document))
            (root / "water/water.json").write_text(json.dumps(water_document))
            (root / "terrain/heightmap.png").write_bytes(png(0))
            (root / "terrain/splatmap.png").write_bytes(png(2))
            archive = root / "terrain-v2.inrealm"
            export_pack(manifest, root, archive)
            with zipfile.ZipFile(archive) as zipped:
                self.assertIn("scene.json", zipped.namelist())
                self.assertNotIn("manifest.json", zipped.namelist())
            destination = root / "imported-v2"
            imported = import_pack(archive, destination)
            self.assertEqual(imported["formatVersion"], 2)
            self.assertEqual(json.loads((destination / "water/water.json").read_text()), water_document)
            self.assertTrue((destination / "terrain/heightmap.png").is_file())

    def test_rejects_parent_traversal(self):
        manifest = sample_manifest()
        manifest["content"]["models"][0]["asset"] = "../../outside.glb"
        with self.assertRaises(ScenePackError):
            validate_manifest(manifest)

    def test_rejects_url_asset_path(self):
        manifest = sample_manifest()
        manifest["content"]["models"][0]["asset"] = "https://example.com/chair.glb"
        with self.assertRaises(ScenePackError):
            validate_manifest(manifest)

    def test_rejects_unsupported_version(self):
        manifest = sample_manifest()
        manifest["formatVersion"] = 2
        with self.assertRaises(ScenePackError):
            validate_manifest(manifest)

    def test_save_as_changes_identity_and_preserves_source(self):
        source = sample_manifest()
        copied = duplicate_manifest(source, "scene_copy", title="Copy")
        self.assertEqual(source["scene"]["id"], "scene_test")
        self.assertEqual(copied["scene"]["id"], "scene_copy")
        self.assertEqual(copied["scene"]["sourceSceneId"], "scene_test")
        self.assertEqual(copied["scene"]["title"], "Copy")

    def test_round_trip_export_import(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            assets = root / "assets"
            (assets / "assets/models").mkdir(parents=True)
            (assets / "assets/models/chair.glb").write_bytes(minimal_glb())
            archive = root / "test.inrealm"
            export_pack(sample_manifest(), assets, archive)
            destination = root / "imported"
            result = import_pack(archive, destination)
            self.assertEqual(result["scene"]["id"], "scene_test")
            self.assertEqual((destination / "assets/models/chair.glb").read_bytes(), minimal_glb())

    def test_import_rejects_zip_slip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "bad.inrealm"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("manifest.json", json.dumps(sample_manifest()))
                zf.writestr("../escape.txt", "not allowed")
            with self.assertRaises(ScenePackError):
                import_pack(archive, root / "out")
            self.assertFalse((root / "escape.txt").exists())


    def test_import_accepts_explicit_directory_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "directories.inrealm"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("manifest.json", json.dumps(sample_manifest()))
                zf.writestr("assets/", "")
                zf.writestr("assets/models/", "")
                zf.writestr("assets/models/chair.glb", minimal_glb())
            destination = root / "out"
            import_pack(archive, destination)
            self.assertTrue((destination / "assets/models/chair.glb").is_file())

    def test_export_accepts_valid_png_environment_signature_and_2_to_1_size(self):
        manifest = {
            "format": "inrealm-scene-pack",
            "formatVersion": 1,
            "scene": {"id": "scene_env", "title": "Environment"},
            "content": {"environment": {
                "type": "equirectangular",
                "image": "assets/environment/sky.png",
            }},
        }
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + struct.pack(">II", 4, 2)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "assets/environment/sky.png"
            image.parent.mkdir(parents=True)
            image.write_bytes(png)
            export_pack(manifest, root, root / "valid.inrealm")

    def test_export_rejects_invalid_png_signature(self):
        manifest = {
            "format": "inrealm-scene-pack",
            "formatVersion": 1,
            "scene": {"id": "scene_env", "title": "Environment"},
            "content": {"environment": {
                "type": "equirectangular",
                "image": "assets/environment/sky.png",
            }},
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "assets/environment/sky.png"
            image.parent.mkdir(parents=True)
            image.write_bytes(b"not-a-png" + b"\x00" * 20)
            with self.assertRaises(ScenePackError):
                export_pack(manifest, root, root / "invalid.inrealm")

    def test_export_accepts_valid_jpeg_environment_signature(self):
        manifest = {
            "format": "inrealm-scene-pack",
            "formatVersion": 1,
            "scene": {"id": "scene_env", "title": "Environment"},
            "content": {"environment": {
                "type": "equirectangular",
                "image": "assets/environment/sky.jpg",
            }},
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "assets/environment/sky.jpg"
            image.parent.mkdir(parents=True)
            image.write_bytes(b"\xff\xd8" + b"minimal-jpeg-test-payload")
            export_pack(manifest, root, root / "valid-jpeg.inrealm")

    def test_rejects_glb_with_non_json_first_chunk(self):
        json_chunk = json.dumps({"asset": {"version": "2.0"}}).encode("utf-8")
        json_chunk += b" " * ((4 - len(json_chunk) % 4) % 4)
        bin_chunk = b"\\x00" * 4
        chunks = (
            struct.pack("<II", len(bin_chunk), 0x004E4942) + bin_chunk
            + struct.pack("<II", len(json_chunk), 0x4E4F534A) + json_chunk
        )
        data = b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks
        with self.assertRaises(ScenePackError):
            validate_asset_bytes("assets/models/bad.glb", data)

    def test_rejects_glb_with_duplicate_json_chunks(self):
        json_chunk = json.dumps({"asset": {"version": "2.0"}}).encode("utf-8")
        json_chunk += b" " * ((4 - len(json_chunk) % 4) % 4)
        one = struct.pack("<II", len(json_chunk), 0x4E4F534A) + json_chunk
        chunks = one + one
        data = b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks
        with self.assertRaises(ScenePackError):
            validate_asset_bytes("assets/models/duplicate.glb", data)

    def test_rejects_glb_with_trailing_partial_chunk(self):
        json_chunk = json.dumps({"asset": {"version": "2.0"}}).encode("utf-8")
        json_chunk += b" " * ((4 - len(json_chunk) % 4) % 4)
        chunks = struct.pack("<II", len(json_chunk), 0x4E4F534A) + json_chunk + b"\\x00" * 4
        data = b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks
        with self.assertRaises(ScenePackError):
            validate_asset_bytes("assets/models/trailing.glb", data)

    def test_export_rejects_external_gltf_uris(self):
        manifest = sample_manifest()
        manifest["content"]["models"][0]["asset"] = "assets/models/chair.gltf"
        gltf = {"asset": {"version": "2.0"}, "buffers": [{"uri": "https://example.com/data.bin"}]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            asset = root / "assets/models/chair.gltf"
            asset.parent.mkdir(parents=True)
            asset.write_text(json.dumps(gltf))
            with self.assertRaises(ScenePackError):
                export_pack(manifest, root, root / "bad.inrealm")

    def test_import_never_overwrites_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            destination = root / "out"
            destination.mkdir()
            (destination / "keep.txt").write_text("keep")
            archive = root / "empty.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("manifest.json", "{}")
            with self.assertRaises(ScenePackError):
                import_pack(archive, destination)
            self.assertEqual((destination / "keep.txt").read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
