// Read-only/error-only probe of AutoX shell input injection using KEYCODE_UNKNOWN.
// No real text or navigation key is sent.
var OUT = "/sdcard/Download/socialai_autox_input_shell_probe.json";

function probe(command) {
    try {
        var out = shell(command, false);
        return {
            ok: true,
            result: out && out.result !== undefined ? String(out.result) : String(out)
        };
    } catch (e) {
        return {ok: false, error: String(e)};
    }
}

var report = {
    schema_version: 1,
    generated_at_ms: Date.now(),
    checks: {}
};
report.checks.keyeventUnknown = probe("input keyevent 0");
report.checks.keycombinationUnknown = probe("input keycombination 0 0");
files.write(OUT, JSON.stringify(report));
