// Read-only probe of InputMethodManager methods exposed on this device.
var OUT = "/sdcard/Download/socialai_autox_keyboard_probe.json";

function probe(name, fn) {
    try {
        return {ok: true, value: fn()};
    } catch (e) {
        return {ok: false, error: String(e)};
    }
}

var manager = context.getSystemService(context.INPUT_METHOD_SERVICE);
var report = {
    schema_version: 1,
    generated_at_ms: Date.now(),
    available: !!manager,
    checks: {}
};
if (manager) {
    report.checks.isAcceptingText = probe("isAcceptingText", function() {
        return !!manager.isAcceptingText();
    });
    report.checks.isActive = probe("isActive", function() {
        return !!manager.isActive();
    });
    report.checks.isInputViewShown = probe("isInputViewShown", function() {
        return !!manager.isInputViewShown();
    });
    report.checks.focusedWindow = probe("focusedWindow", function() {
        var view = context.getCurrentFocus && context.getCurrentFocus();
        return view ? String(view.getClass().getName()) : null;
    });
}
files.write(OUT, JSON.stringify(report));
