// InRealm2 region gateway (hardened prototype)
// Place in a scripted prim in the target SL region.
// LSL cannot silently open a web page. llLoadURL displays a viewer confirmation dialog.
//
// Configure before use:
//   API_URL        – backend region-presence endpoint
//   GATEWAY_TOKEN  – unique revocable token from POST /api/v1/gateways (one-time reveal)

string API_URL = "http://127.0.0.1:8000/api/v1/sl/region-presence";
string GATEWAY_TOKEN = "REPLACE_WITH_UNIQUE_REVOCABLE_GATEWAY_TOKEN";

integer POLL_SECONDS = 5;
integer MAX_RETRIES = 2;
float RETRY_DELAY = 3.0;
integer PROMPT_COOLDOWN_SECONDS = 120;  // avoid re-prompting the same avatar too soon

list gPresent = [];
list gPending = [];          // avatar keys waiting for HTTP response
list gRetryCount = [];       // parallel to gPending
list gLastPrompted = [];     // [avatar_key, unix_time, ...]
list gRequestAvatars = [];   // request_id -> avatar key tracking via parallel lists
list gRequestIds = [];

integer containsKey(list values, key value)
{
    return llListFindList(values, [value]) != -1;
}

integer indexOfKey(list values, key value)
{
    return llListFindList(values, [value]);
}

integer recentlyPrompted(key avatar_id)
{
    integer i = llListFindList(gLastPrompted, [avatar_id]);
    if (i == -1) return FALSE;
    integer when = llList2Integer(gLastPrompted, i + 1);
    return (llGetUnixTime() - when) < PROMPT_COOLDOWN_SECONDS;
}

markPrompted(key avatar_id)
{
    integer i = llListFindList(gLastPrompted, [avatar_id]);
    if (i != -1)
    {
        gLastPrompted = llListReplaceList(gLastPrompted, [llGetUnixTime()], i + 1, i + 1);
    }
    else
    {
        gLastPrompted += [avatar_id, llGetUnixTime()];
    }
}

// Cap last-prompted list size
trimPromptHistory()
{
    while (llGetListLength(gLastPrompted) > 40)
    {
        gLastPrompted = llDeleteSubList(gLastPrompted, 0, 1);
    }
}

sendPresence(key avatar_id, integer retry_index)
{
    string payload = llList2Json(JSON_OBJECT, [
        "region_name", llGetRegionName(),
        "region_corner", (string)llGetRegionCorner(),
        "gateway_owner_id", (string)llGetOwner(),
        "avatar_id", (string)avatar_id
    ]);

    key req = llHTTPRequest(API_URL, [
        HTTP_METHOD, "POST",
        HTTP_MIMETYPE, "application/json",
        HTTP_CUSTOM_HEADER, "X-InRealm-Gateway", GATEWAY_TOKEN,
        HTTP_BODY_MAXLENGTH, 4096
    ], payload);

    gRequestIds += [req];
    gRequestAvatars += [avatar_id];

    // Ensure avatar is tracked in pending with retry count
    integer pi = indexOfKey(gPending, avatar_id);
    if (pi == -1)
    {
        gPending += [avatar_id];
        gRetryCount += [retry_index];
    }
    else
    {
        gRetryCount = llListReplaceList(gRetryCount, [retry_index], pi, pi);
    }
}

default
{
    state_entry()
    {
        llSetTimerEvent((float)POLL_SECONDS);
        llOwnerSay("InRealm2 gateway started for region: " + llGetRegionName());
        llOwnerSay("API: " + API_URL);
    }

    on_rez(integer start_param)
    {
        llResetScript();
    }

    changed(integer change)
    {
        if (change & (CHANGED_REGION | CHANGED_OWNER))
        {
            llResetScript();
        }
    }

    timer()
    {
        list agents = llGetAgentList(AGENT_LIST_REGION, []);
        list current = [];
        integer i;
        integer count = llGetListLength(agents);

        for (i = 0; i < count; ++i)
        {
            key avatar_id = llList2Key(agents, i);
            current += [avatar_id];

            if (!containsKey(gPresent, avatar_id)
                && !containsKey(gPending, avatar_id)
                && !recentlyPrompted(avatar_id))
            {
                sendPresence(avatar_id, 0);
            }
        }

        gPresent = current;

        // Drop pending for avatars who left
        list stillPending = [];
        list stillRetries = [];
        integer p;
        for (p = 0; p < llGetListLength(gPending); ++p)
        {
            key pending_id = llList2Key(gPending, p);
            if (containsKey(current, pending_id))
            {
                stillPending += [pending_id];
                stillRetries += [llList2Integer(gRetryCount, p)];
            }
        }
        gPending = stillPending;
        gRetryCount = stillRetries;
        trimPromptHistory();
    }

    http_response(key request_id, integer status, list metadata, string body)
    {
        integer ri = llListFindList(gRequestIds, [request_id]);
        key avatar_id = NULL_KEY;
        if (ri != -1)
        {
            avatar_id = llList2Key(gRequestAvatars, ri);
            gRequestIds = llDeleteSubList(gRequestIds, ri, ri);
            gRequestAvatars = llDeleteSubList(gRequestAvatars, ri, ri);
        }

        integer pi = indexOfKey(gPending, avatar_id);
        integer retries = 0;
        if (pi != -1)
        {
            retries = llList2Integer(gRetryCount, pi);
        }

        if (status != 200)
        {
            if (avatar_id != NULL_KEY && retries < MAX_RETRIES && containsKey(gPresent, avatar_id))
            {
                // Simple delayed retry via timer-driven re-queue: remove from pending so timer can pick up,
                // but bump a soft retry by re-adding after short wait is hard in pure LSL without sensors.
                // Instead, re-send immediately with incremented retry (bounded).
                llOwnerSay("InRealm2 gateway HTTP " + (string)status + " — retry " + (string)(retries + 1));
                if (pi != -1)
                {
                    gPending = llDeleteSubList(gPending, pi, pi);
                    gRetryCount = llDeleteSubList(gRetryCount, pi, pi);
                }
                sendPresence(avatar_id, retries + 1);
            }
            else
            {
                llOwnerSay("InRealm2 gateway request failed (HTTP " + (string)status + ").");
                if (pi != -1)
                {
                    gPending = llDeleteSubList(gPending, pi, pi);
                    gRetryCount = llDeleteSubList(gRetryCount, pi, pi);
                }
            }
            return;
        }

        // Success path
        if (pi != -1)
        {
            gPending = llDeleteSubList(gPending, pi, pi);
            gRetryCount = llDeleteSubList(gRetryCount, pi, pi);
        }

        key resp_avatar = (key)llJsonGetValue(body, ["avatar_id"]);
        string scene_url = llJsonGetValue(body, ["url"]);

        if (resp_avatar == NULL_KEY || scene_url == JSON_INVALID || scene_url == "")
        {
            llOwnerSay("InRealm2 returned an invalid visitor response.");
            return;
        }

        if (containsKey(gPresent, resp_avatar) && !recentlyPrompted(resp_avatar))
        {
            llLoadURL(resp_avatar, "Open the InRealm Scene preview", scene_url);
            markPrompted(resp_avatar);
        }
    }
}