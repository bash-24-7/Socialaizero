/* Read-only bridge: copy the current Android clipboard to a result file. */
var BRIDGE_ROOT = "/sdcard/Download/socialai_autox_bridge";
var RESULT_PATH = BRIDGE_ROOT + "/socialai_clipboard_read_result.json";

function writeResult(result) {
    files.write(RESULT_PATH, JSON.stringify(result));
}

function main() {
    try {
        var ctx = (typeof context !== "undefined" && context) ? context : null;
        if (!ctx && typeof activity !== "undefined" && activity) ctx = activity;
        if (!ctx) {
            return writeResult({
                ok: false,
                error_code: "ANDROID_CONTEXT_UNAVAILABLE"
            });
        }
        var manager = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE);
        if (!manager) {
            return writeResult({ok: false, error_code: "CLIPBOARD_MANAGER_UNAVAILABLE"});
        }
        var clip = manager.getPrimaryClip();
        var text = "";
        if (clip && typeof clip.getItemCount === "function" && clip.getItemCount() > 0) {
            var item = clip.getItemAt(0);
            if (item && typeof item.getText === "function") {
                text = String(item.getText() || "");
            }
        }
        writeResult({ok: true, text: text});
    } catch (error) {
        writeResult({ok: false, error_code: "CLIPBOARD_READ_FAILED", error: String(error)});
    }
}

main();
