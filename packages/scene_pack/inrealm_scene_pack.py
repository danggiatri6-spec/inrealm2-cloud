"""Safe Scene Pack v1 import/export primitives (Python standard library only)."""
from __future__ import annotations

import json
import math
import re
import stat
import struct
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

FORMAT = "inrealm-scene-pack"
VERSION = 1
MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 1 * 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_FILES = 2000
MAX_COMPRESSION_RATIO = 1000


class ScenePackError(ValueError):
    """Raised when a Scene Pack is invalid or unsafe."""


def _asset_path(value: Any, *, model: bool = False) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ScenePackError("asset path must be a non-empty string of at most 512 characters")
    if "\x00" in value or "\\" in value or ":" in value or value.startswith("/"):
        raise ScenePackError(f"unsafe asset path: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in value.split("/")):
        raise ScenePackError(f"asset path must be normalized and relative: {value!r}")
    if path.as_posix() != value or any(not (c.isascii() and (c.isalnum() or c in "._/-")) for c in value):
        raise ScenePackError(f"asset path is not normalized or contains unsupported characters: {value!r}")
    if model and (not value.startswith("assets/models/") or path.suffix.lower() not in (".gltf", ".glb")):
        raise ScenePackError("model assets must be .gltf or .glb files under assets/models/")
    return value


def _number_array(value: Any, length: int, label: str) -> None:
    if (not isinstance(value, list) or len(value) != length
            or any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in value)):
        raise ScenePackError(f"{label} must contain exactly {length} numbers")


def _finite_number(value: Any, label: str, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScenePackError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ScenePackError(f"{label} must be a finite number")
    if minimum is not None and number < minimum:
        raise ScenePackError(f"{label} is below its minimum")
    if maximum is not None and number > maximum:
        raise ScenePackError(f"{label} is above its maximum")
    return number


def _validate_v2_water(water: Any) -> None:
    if not isinstance(water, dict):
        raise ScenePackError("water document must be an object")
    allowed = {"enabled", "levelY", "shallowColor", "deepColor", "ocean", "lakes", "streams"}
    if set(water) - allowed or not {"ocean", "lakes", "streams"}.issubset(water):
        raise ScenePackError("water document must contain ocean, lakes, and streams only")
    for key in ("enabled",):
        if key in water and not isinstance(water[key], bool):
            raise ScenePackError(f"water.{key} must be boolean")
    for key in ("levelY",):
        if key in water:
            _finite_number(water[key], f"water.{key}")
    for key in ("shallowColor", "deepColor"):
        if key in water and (not isinstance(water[key], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", water[key])):
            raise ScenePackError(f"water.{key} must be a six-digit hex color")

    ocean = water["ocean"]
    ocean_keys = {"enabled", "levelMeters", "shallowColor", "deepColor", "waveAmplitude", "waveFrequency", "horizonFog"}
    if not isinstance(ocean, dict) or set(ocean) - ocean_keys or not ocean_keys.issubset(ocean):
        raise ScenePackError("water.ocean has missing or unsupported fields")
    if not isinstance(ocean["enabled"], bool) or not isinstance(ocean["horizonFog"], bool):
        raise ScenePackError("water.ocean enabled and horizonFog must be boolean")
    _finite_number(ocean["levelMeters"], "water.ocean.levelMeters")
    _finite_number(ocean["waveAmplitude"], "water.ocean.waveAmplitude", 0, 20)
    _finite_number(ocean["waveFrequency"], "water.ocean.waveFrequency", 0, 100)
    for key in ("shallowColor", "deepColor"):
        if not isinstance(ocean[key], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", ocean[key]):
            raise ScenePackError(f"water.ocean.{key} must be a six-digit hex color")
    legacy_pairs = {
        "enabled": ocean["enabled"],
        "levelY": ocean["levelMeters"],
        "shallowColor": ocean["shallowColor"],
        "deepColor": ocean["deepColor"],
    }
    for key, expected in legacy_pairs.items():
        if key in water and water[key] != expected:
            raise ScenePackError(f"legacy water.{key} must match water.ocean")

    lakes = water["lakes"]
    if not isinstance(lakes, list) or len(lakes) > 512:
        raise ScenePackError("water.lakes must be an array with at most 512 entries")
    lake_ids: set[str] = set()
    for lake in lakes:
        required_lake_keys = {"id", "center", "radiusMeters", "elevationMeters", "rippleStrength"}
        if (not isinstance(lake, dict) or not required_lake_keys.issubset(lake)
                or set(lake) - (required_lake_keys | {"boundaryPoints"})):
            raise ScenePackError("each lake must contain the required fields and optional boundaryPoints")

        lake_id = lake["id"]
        if not isinstance(lake_id, str) or not lake_id or len(lake_id) > 128 or lake_id in lake_ids:
            raise ScenePackError("lake ids must be unique non-empty strings")
        lake_ids.add(lake_id)
        center = lake["center"]
        if not isinstance(center, dict) or set(center) != {"x", "z"}:
            raise ScenePackError("lake.center must contain x and z")
        _finite_number(center["x"], "lake.center.x")
        _finite_number(center["z"], "lake.center.z")
        _finite_number(lake["radiusMeters"], "lake.radiusMeters", 0.1, 100000)
        _finite_number(lake["elevationMeters"], "lake.elevationMeters")
        _finite_number(lake["rippleStrength"], "lake.rippleStrength", 0, 1)
        if "boundaryPoints" in lake:
            boundary = lake["boundaryPoints"]
            if not isinstance(boundary, list) or not 3 <= len(boundary) <= 256:
                raise ScenePackError("lake.boundaryPoints must contain between 3 and 256 points")
            for point in boundary:
                if not isinstance(point, dict) or set(point) != {"x", "z"}:
                    raise ScenePackError("lake boundary points must contain x and z")
                _finite_number(point["x"], "lake.boundaryPoint.x")
                _finite_number(point["z"], "lake.boundaryPoint.z")

    streams = water["streams"]
    if not isinstance(streams, list) or len(streams) > 512:
        raise ScenePackError("water.streams must be an array with at most 512 entries")
    stream_ids: set[str] = set()
    for stream in streams:
        if not isinstance(stream, dict) or set(stream) != {"id", "points", "widthMeters", "flowSpeed", "foamIntensity"}:
            raise ScenePackError("each stream must contain id, points, widthMeters, flowSpeed, and foamIntensity")
        stream_id = stream["id"]
        if not isinstance(stream_id, str) or not stream_id or len(stream_id) > 128 or stream_id in stream_ids:
            raise ScenePackError("stream ids must be unique non-empty strings")
        stream_ids.add(stream_id)
        points = stream["points"]
        if not isinstance(points, list) or not 3 <= len(points) <= 256:
            raise ScenePackError("stream.points must contain between 3 and 256 points")
        for point in points:
            if not isinstance(point, dict) or set(point) != {"x", "z"}:
                raise ScenePackError("stream points must contain x and z")
            _finite_number(point["x"], "stream.point.x")
            _finite_number(point["z"], "stream.point.z")
        _finite_number(stream["widthMeters"], "stream.widthMeters", 0.1, 10000)
        _finite_number(stream["flowSpeed"], "stream.flowSpeed", 0, 100)
        _finite_number(stream["foamIntensity"], "stream.foamIntensity", 0, 1)


def _validate_v2_manifest(manifest: dict[str, Any]) -> set[str]:
    if set(manifest) != {"format", "formatVersion", "scene", "sceneDocument", "waterDocument"}:
        raise ScenePackError("v2 manifest must contain format, formatVersion, scene, sceneDocument, and waterDocument")
    if manifest.get("format") != FORMAT or manifest.get("formatVersion") != 2:
        raise ScenePackError("unsupported Scene Pack format or version")
    scene = manifest.get("scene")
    if not isinstance(scene, dict) or set(scene) - {"id", "title", "description", "createdAt", "updatedAt"}:
        raise ScenePackError("v2 scene identity contains unsupported fields")
    if not isinstance(scene.get("id"), str) or not scene["id"] or len(scene["id"]) > 128 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in scene["id"]):
        raise ScenePackError("v2 scene.id is invalid")
    if not isinstance(scene.get("title"), str) or not scene["title"].strip() or len(scene["title"]) > 160:
        raise ScenePackError("v2 scene.title is invalid")

    document = manifest.get("sceneDocument")
    if not isinstance(document, dict) or set(document) - {"version", "terrain", "water", "environment", "assets"}:
        raise ScenePackError("sceneDocument contains unsupported fields")
    if document.get("version") != 2:
        raise ScenePackError("sceneDocument.version must be 2")
    terrain = document.get("terrain")
    if not isinstance(terrain, dict) or set(terrain) != {"sizeMeters", "heightRangeMeters", "heightmap", "splatmap", "resolution"}:
        raise ScenePackError("sceneDocument.terrain has missing or unsupported fields")
    _finite_number(terrain["sizeMeters"], "terrain.sizeMeters", 0.01, 1000000)
    height_range = terrain["heightRangeMeters"]
    if not isinstance(height_range, list) or len(height_range) != 2:
        raise ScenePackError("terrain.heightRangeMeters must contain two numbers")
    low = _finite_number(height_range[0], "terrain.heightRangeMeters[0]")
    high = _finite_number(height_range[1], "terrain.heightRangeMeters[1]")
    if high <= low:
        raise ScenePackError("terrain height range must be increasing")
    resolution = terrain["resolution"]
    if isinstance(resolution, bool) or not isinstance(resolution, int) or resolution not in (256, 512):
        raise ScenePackError("terrain.resolution must be 256 or 512")
    if terrain["heightmap"] != "terrain/heightmap.png" or terrain["splatmap"] != "terrain/splatmap.png":
        raise ScenePackError("terrain map paths must use the standard Scene Pack v2 paths")
    if document.get("water") != "water/water.json":
        raise ScenePackError("sceneDocument.water must be water/water.json")
    environment = document.get("environment")
    if not isinstance(environment, dict) or set(environment) != {"skySource", "weather", "timeOfDay", "fogDensity"}:
        raise ScenePackError("sceneDocument.environment has missing or unsupported fields")
    if environment["skySource"] not in ("sl-native", "custom"):
        raise ScenePackError("environment.skySource is invalid")
    if environment["weather"] not in ("clear", "sunset", "night", "cloudy", "light-rain", "heavy-rain", "snow"):
        raise ScenePackError("environment.weather is invalid")
    _finite_number(environment["timeOfDay"], "environment.timeOfDay", 0, 24)
    _finite_number(environment["fogDensity"], "environment.fogDensity", 0, 1)
    _validate_v2_water(manifest.get("waterDocument"))

    refs = {"scene.json", "water/water.json", "terrain/heightmap.png", "terrain/splatmap.png"}
    assets = document.get("assets", [])
    if not isinstance(assets, list) or len(assets) > MAX_FILES:
        raise ScenePackError("sceneDocument.assets must be an array with at most 2000 entries")
    for asset in assets:
        if not isinstance(asset, dict) or set(asset) != {"path", "contentType"}:
            raise ScenePackError("sceneDocument asset entries must contain path and contentType")
        path = _asset_path(asset["path"])
        if path in refs:
            raise ScenePackError("sceneDocument asset path is duplicated")
        if not isinstance(asset["contentType"], str) or len(asset["contentType"]) > 128:
            raise ScenePackError("sceneDocument asset contentType is invalid")
        refs.add(path)
    return refs


def validate_manifest(manifest: Any) -> set[str]:
    """Validate v1 structure and return all directly referenced asset paths."""
    if not isinstance(manifest, dict):
        raise ScenePackError("manifest root must be an object")
    if manifest.get("formatVersion") == 2:
        return _validate_v2_manifest(manifest)
    if set(manifest) != {"format", "formatVersion", "scene", "content"}:
        raise ScenePackError("manifest must contain only format, formatVersion, scene, and content")
    if manifest.get("format") != FORMAT or manifest.get("formatVersion") != VERSION:
        raise ScenePackError("unsupported Scene Pack format or version")

    scene = manifest.get("scene")
    if not isinstance(scene, dict) or not {"id", "title"}.issubset(scene):
        raise ScenePackError("scene must contain id and title")
    if set(scene) - {"id", "title", "description", "createdAt", "updatedAt", "sourceSceneId"}:
        raise ScenePackError("scene contains unsupported fields")
    if not isinstance(scene["id"], str) or not scene["id"] or len(scene["id"]) > 128:
        raise ScenePackError("scene.id must be a non-empty string up to 128 characters")
    if not all(c.isascii() and (c.isalnum() or c in "_-") for c in scene["id"]):
        raise ScenePackError("scene.id may contain only letters, digits, underscore, and hyphen")
    if not isinstance(scene["title"], str) or not scene["title"].strip() or len(scene["title"]) > 160:
        raise ScenePackError("scene.title must be a non-empty string up to 160 characters")
    if "description" in scene and (not isinstance(scene["description"], str) or len(scene["description"]) > 4000):
        raise ScenePackError("scene.description must be a string up to 4000 characters")
    for field in ("createdAt", "updatedAt"):
        if field in scene and not isinstance(scene[field], str):
            raise ScenePackError(f"scene.{field} must be an ISO date-time string")
    if "sourceSceneId" in scene and not isinstance(scene["sourceSceneId"], str):
        raise ScenePackError("scene.sourceSceneId must be a string")

    content = manifest.get("content")
    if not isinstance(content, dict) or set(content) - {"environment", "models", "thumbnail"}:
        raise ScenePackError("content must be an object with supported fields only")
    if "environment" not in content and "models" not in content:
        raise ScenePackError("content must define an environment or models")
    refs: set[str] = set()

    if "environment" in content:
        env = content["environment"]
        if not isinstance(env, dict) or set(env) - {"type", "image", "rotationDegrees", "exposure"}:
            raise ScenePackError("environment contains unsupported fields")
        if env.get("type") != "equirectangular":
            raise ScenePackError("environment.type must be equirectangular")
        image = _asset_path(env.get("image"))
        if not image.startswith("assets/environment/") or Path(image).suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            raise ScenePackError("environment image must be JPEG, PNG, or WebP under assets/environment/")
        refs.add(image)
        rotation = env.get("rotationDegrees", 0)
        exposure = env.get("exposure", 1)
        if isinstance(rotation, bool) or not isinstance(rotation, (int, float)) or not -360000 <= rotation <= 360000:
            raise ScenePackError("environment.rotationDegrees is out of range")
        if isinstance(exposure, bool) or not isinstance(exposure, (int, float)) or not 0 < exposure <= 64:
            raise ScenePackError("environment.exposure must be greater than 0 and at most 64")

    if "models" in content:
        models = content["models"]
        if not isinstance(models, list) or len(models) > 10000:
            raise ScenePackError("content.models must be an array with at most 10000 entries")
        ids: set[str] = set()
        for model in models:
            if not isinstance(model, dict) or set(model) - {"id", "name", "asset", "position", "rotation", "scale"}:
                raise ScenePackError("model contains unsupported fields")
            if (not isinstance(model.get("id"), str) or not model["id"] or len(model["id"]) > 128
                    or not all(c.isascii() and (c.isalnum() or c in "_-") for c in model["id"])
                    or model["id"] in ids):
                raise ScenePackError("each model must have a unique id using letters, digits, underscore, or hyphen")
            ids.add(model["id"])
            refs.add(_asset_path(model.get("asset"), model=True))
            if "name" in model and (not isinstance(model["name"], str) or len(model["name"]) > 160):
                raise ScenePackError("model.name must be a string up to 160 characters")
            if "position" in model:
                _number_array(model["position"], 3, "model.position")
            if "rotation" in model:
                _number_array(model["rotation"], 4, "model.rotation")
            if "scale" in model:
                _number_array(model["scale"], 3, "model.scale")

    if "thumbnail" in content:
        thumbnail = _asset_path(content["thumbnail"])
        if not thumbnail.startswith("thumbnails/"):
            raise ScenePackError("content.thumbnail must be under thumbnails/")
        refs.add(thumbnail)
    return refs


def _image_dimensions(data: bytes, suffix: str) -> tuple[int, int] | None:
    """Read dimensions for PNG/JPEG/WebP without an imaging dependency."""
    if suffix == ".png" and len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if suffix in (".jpg", ".jpeg") and data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            i += 2
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if i + 2 > len(data):
                break
            size = int.from_bytes(data[i:i + 2], "big")
            if size < 2 or i + size > len(data):
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                return (int.from_bytes(data[i + 5:i + 7], "big"),
                        int.from_bytes(data[i + 3:i + 5], "big"))
            i += size
    # WebP dimension parsing is deliberately deferred; signature is still checked.
    if suffix == ".webp" and len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return None
    return None


def _validate_gltf_document(document: Any, path: str) -> None:
    if not isinstance(document, dict) or not isinstance(document.get("asset"), dict) or document["asset"].get("version") != "2.0":
        raise ScenePackError(f"glTF asset.version must be 2.0: {path}")
    # V1 keeps packs self-contained and prevents the browser from fetching arbitrary URLs.
    for section in ("buffers", "images"):
        for entry in document.get(section, []):
            if isinstance(entry, dict) and "uri" in entry:
                uri = entry["uri"]
                if not isinstance(uri, str) or not uri.startswith("data:"):
                    raise ScenePackError(f"glTF external URI is not allowed in v1; embed resources as data URIs or use GLB: {path}")


def validate_asset_bytes(path: str, data: bytes, *, expected_resolution: int | None = None) -> None:
    suffix = Path(path).suffix.lower()
    if path in ("terrain/heightmap.png", "terrain/splatmap.png"):
        if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise ScenePackError(f"invalid terrain PNG header: {path}")
        width, height = struct.unpack(">II", data[16:24])
        bit_depth, color_type, compression, filtering, interlace = data[24:29]
        expected_type = 0 if path.endswith("heightmap.png") else 2
        if width not in (256, 512) or height != width:
            raise ScenePackError(f"terrain PNG must be square 256x256 or 512x512: {path}")
        if expected_resolution is not None and (width != expected_resolution or height != expected_resolution):
            raise ScenePackError(f"terrain PNG dimensions must match scene.json resolution {expected_resolution}: {path}")
        if bit_depth != 8 or color_type != expected_type or compression != 0 or filtering != 0 or interlace != 0:
            raise ScenePackError(f"terrain PNG must be 8-bit {'grayscale' if expected_type == 0 else 'RGB'}: {path}")
    if path.startswith("assets/environment/"):
        if suffix == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ScenePackError(f"invalid PNG signature: {path}")
        if suffix in (".jpg", ".jpeg") and not data.startswith(b"\xff\xd8"):
            raise ScenePackError(f"invalid JPEG signature: {path}")
        if suffix == ".webp" and not (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
            raise ScenePackError(f"invalid WebP signature: {path}")
        dims = _image_dimensions(data, suffix)
        if dims and dims[0] != dims[1] * 2:
            raise ScenePackError(f"equirectangular environment image must have 2:1 dimensions: {path}")
    if suffix == ".glb":
        if len(data) < 20 or data[:4] != b"glTF":
            raise ScenePackError(f"invalid GLB header: {path}")
        version, declared_length = struct.unpack("<II", data[4:12])
        if version != 2 or declared_length != len(data):
            raise ScenePackError(f"GLB must be version 2 with a correct declared length: {path}")
        offset = 12
        found_json = False
        found_bin = False
        chunk_index = 0
        while offset < len(data):
            if offset + 8 > len(data):
                raise ScenePackError(f"truncated GLB chunk header: {path}")
            chunk_length, chunk_type = struct.unpack("<II", data[offset:offset + 8])
            offset += 8
            if chunk_length % 4:
                raise ScenePackError(f"GLB chunk length must be 4-byte aligned: {path}")
            if chunk_length > len(data) - offset:
                raise ScenePackError(f"truncated GLB chunk: {path}")
            chunk = data[offset:offset + chunk_length]
            offset += chunk_length
            if chunk_index == 0 and chunk_type != 0x4E4F534A:
                raise ScenePackError(f"GLB JSON chunk must be first: {path}")
            if chunk_type == 0x4E4F534A:
                if found_json:
                    raise ScenePackError(f"GLB must contain exactly one JSON chunk: {path}")
                try:
                    document = json.loads(chunk.decode("utf-8").rstrip(" \t\r\n\x00"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ScenePackError(f"invalid GLB JSON chunk: {path}") from exc
                _validate_gltf_document(document, path)
                found_json = True
            elif chunk_type == 0x004E4942:
                if not found_json or found_bin:
                    raise ScenePackError(f"GLB BIN chunk is duplicated or out of order: {path}")
                found_bin = True
            chunk_index += 1
        if not found_json:
            raise ScenePackError(f"GLB is missing its JSON chunk: {path}")
    elif suffix == ".gltf":
        try:
            document = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ScenePackError(f"invalid glTF JSON: {path}") from exc
        _validate_gltf_document(document, path)


def _manifest_bytes(manifest: dict[str, Any]) -> bytes:
    return (json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def export_pack(manifest: dict[str, Any], asset_root: str | Path, output_path: str | Path) -> Path:
    """Write a self-contained .inrealm ZIP. Only referenced assets are exported."""
    refs = validate_manifest(manifest)
    root = Path(asset_root).resolve()
    output = Path(output_path)
    payloads: dict[str, bytes] = {}
    for name in sorted(refs):
        candidate = (root / Path(*PurePosixPath(name).parts)).resolve()
        if root not in candidate.parents or not candidate.is_file():
            raise ScenePackError(f"referenced asset is missing or escapes asset root: {name}")
        data = candidate.read_bytes()
        if len(data) > MAX_FILE_BYTES:
            raise ScenePackError(f"asset exceeds per-file limit: {name}")
        validate_asset_bytes(name, data)
        payloads[name] = data
    is_v2 = manifest.get("formatVersion") == 2
    if is_v2:
        expected_documents = {
            "scene.json": manifest["sceneDocument"],
            "water/water.json": manifest["waterDocument"],
        }
        for name, expected in expected_documents.items():
            try:
                actual = json.loads(payloads[name].decode("utf-8"))
            except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ScenePackError(f"invalid or missing v2 JSON asset: {name}") from exc
            if actual != expected:
                raise ScenePackError(f"asset does not match v2 document: {name}")
        if any(len(payloads[name]) > MAX_MANIFEST_BYTES for name in expected_documents):
            raise ScenePackError("v2 scene or water JSON exceeds size limit")
        metadata_bytes = 0
    else:
        manifest_data = _manifest_bytes(manifest)
        if len(manifest_data) > MAX_MANIFEST_BYTES:
            raise ScenePackError("manifest exceeds size limit")
        metadata_bytes = len(manifest_data)
    total = metadata_bytes + sum(map(len, payloads.values()))
    if total > MAX_TOTAL_BYTES:
        raise ScenePackError("pack exceeds total uncompressed size limit")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        if not is_v2:
            archive.writestr(MANIFEST_NAME, manifest_data)
        for name, data in payloads.items():
            archive.writestr(name, data)
    return output


def import_pack(pack_path: str | Path, destination: str | Path) -> dict[str, Any]:
    """Safely validate and extract a pack without using ZipFile.extract()."""
    destination = Path(destination).resolve()
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ScenePackError("destination must be an empty directory; import never overwrites files")
    destination.mkdir(parents=True, exist_ok=True)

    try:
        archive = zipfile.ZipFile(pack_path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ScenePackError("input is not a valid ZIP Scene Pack") from exc

    with archive:
        infos = archive.infolist()
        if not infos or len(infos) > MAX_FILES:
            raise ScenePackError("archive file count is invalid or exceeds limit")
        names: set[str] = set()
        directory_names: set[str] = set()
        total = 0
        for info in infos:
            name = info.filename
            if name.endswith("/"):
                directory = _asset_path(name[:-1])
                if directory in directory_names or directory in names:
                    raise ScenePackError(f"duplicate archive entry: {name}")
                directory_names.add(directory)
                continue
            if name in names or name in directory_names:
                raise ScenePackError(f"duplicate archive entry: {name}")
            _asset_path(name)
            names.add(name)
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ScenePackError(f"symbolic links are not allowed: {name}")
            if info.file_size > MAX_FILE_BYTES:
                raise ScenePackError(f"archive member exceeds per-file limit: {name}")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise ScenePackError("archive exceeds total uncompressed size limit")
            if info.compress_size == 0 and info.file_size > 0:
                raise ScenePackError(f"invalid compressed size: {name}")
            if info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                raise ScenePackError(f"compression ratio exceeds limit: {name}")
        has_v1_manifest = MANIFEST_NAME in names
        if has_v1_manifest:
            if archive.getinfo(MANIFEST_NAME).file_size > MAX_MANIFEST_BYTES:
                raise ScenePackError("manifest exceeds size limit")
            try:
                manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ScenePackError("manifest.json is not valid UTF-8 JSON") from exc
        else:
            if "scene.json" not in names or "water/water.json" not in names:
                raise ScenePackError("v2 archive requires scene.json and water/water.json")
            if archive.getinfo("scene.json").file_size > MAX_MANIFEST_BYTES or archive.getinfo("water/water.json").file_size > MAX_MANIFEST_BYTES:
                raise ScenePackError("v2 scene or water JSON exceeds size limit")
            try:
                scene_document = json.loads(archive.read("scene.json").decode("utf-8"))
                water_document = json.loads(archive.read("water/water.json").decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ScenePackError("v2 scene or water document is not valid UTF-8 JSON") from exc
            manifest = {
                "format": FORMAT,
                "formatVersion": 2,
                "scene": {"id": "local_scene", "title": "Imported Scene"},
                "sceneDocument": scene_document,
                "waterDocument": water_document,
            }
        refs = validate_manifest(manifest)
        if not refs.issubset(names):
            missing = sorted(refs - names)
            raise ScenePackError(f"manifest references missing assets: {', '.join(missing)}")
        if not has_v1_manifest:
            for name, expected in (
                ("scene.json", manifest["sceneDocument"]),
                ("water/water.json", manifest["waterDocument"]),
            ):
                try:
                    actual = json.loads(archive.read(name).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ScenePackError(f"invalid JSON asset: {name}") from exc
                if actual != expected:
                    raise ScenePackError(f"v2 JSON asset does not match its document: {name}")
        allowed_names = refs | ({MANIFEST_NAME} if has_v1_manifest else set())
        unexpected = names - allowed_names
        if unexpected:
            raise ScenePackError(f"archive contains unreferenced files: {', '.join(sorted(unexpected))}")
        for directory in directory_names:
            if not any(name.startswith(directory + "/") for name in allowed_names if name != MANIFEST_NAME):
                raise ScenePackError(f"archive contains an unused directory: {directory}")
        payloads: dict[str, bytes] = {}
        for name in sorted(refs):
            data = archive.read(name)
            validate_asset_bytes(name, data)
            target = (destination / Path(*PurePosixPath(name).parts)).resolve()
            if destination not in target.parents:
                raise ScenePackError(f"archive path escapes destination: {name}")
            payloads[name] = data
        # Validate the complete archive before writing any files to disk.
        for name, data in payloads.items():
            target = destination / Path(*PurePosixPath(name).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if has_v1_manifest:
            (destination / MANIFEST_NAME).write_bytes(_manifest_bytes(manifest))
    return manifest


def duplicate_manifest(manifest: dict[str, Any], new_scene_id: str, *, title: str | None = None) -> dict[str, Any]:
    """Return Save As metadata without mutating the source manifest."""
    validate_manifest(manifest)
    if not new_scene_id or not all(c.isalnum() or c in "_-" for c in new_scene_id):
        raise ScenePackError("new_scene_id contains unsupported characters")
    duplicate = json.loads(json.dumps(manifest))
    duplicate["scene"]["sourceSceneId"] = manifest["scene"]["id"]
    duplicate["scene"]["id"] = new_scene_id
    if title is not None:
        if not title.strip() or len(title) > 160:
            raise ScenePackError("title must be non-empty and at most 160 characters")
        duplicate["scene"]["title"] = title
    return duplicate
