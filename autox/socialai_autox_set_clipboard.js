/* Bounded helper: set the Android clipboard to an exact Python-owned file. */
var BRIDGE_ROOT = "/sdcard/Download/socialai_autox_bridge";
var INPUT_PATH = BRIDGE_ROOT + "/socialai_caption_payload.txt";
var RESULT_PATH = BRIDGE_ROOT + "/socialai_clipboard_result.json";

function writeResult(result) {
    files.write(RESULT_PATH, JSON.stringify(result));
}

function main() {
    try {
        var text = files.read(INPUT_PATH);
        var ctx = (typeof context !== "undefined" && context) ? context : null;
        if (!ctx && typeof activity !== "undefined" && activity) ctx = activity;
        if (!ctx) {
            return writeResult({
                ok: false,
                error_code: "ANDROID_CONTEXT_UNAVAILABLE",
                globals: {context: typeof context, activity: typeof activity, app: typeof app}
            });
        }
        var manager = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE);
        if (!manager) {
            return writeResult({ok: false, error_code: "CLIPBOARD_MANAGER_UNAVAILABLE"});
        }
        manager.setPrimaryClip(
            android.content.ClipData.newPlainText("SocialAI-Zero caption", text)
        );
        // The exact text is verified after paste from the MBS hierarchy. A
        // readback from this helper's service context is not authoritative
        // and can be unavailable on Android, so it is diagnostic only.
        var clip = manager.getPrimaryClip();
        var item = clip && clip.getItemCount() > 0 ? clip.getItemAt(0) : null;
        var observed = item ? String(item.coerceToString() || "") : null;
        writeResult({
            ok: true,
            error_code: null,
            length: text.length,
            readback_available: observed !== null,
            readback_matches: observed === null ? null : observed === text
        });
    } catch (error) {
        writeResult({ok: false, error_code: "CLIPBOARD_SCRIPT_ERROR", message: String(error)});
    }
}

main();
