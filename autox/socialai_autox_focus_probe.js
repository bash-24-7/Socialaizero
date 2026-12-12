// Read-only probe of focused editable discovery through Android accessibility.
// It performs no click, text change, publication, or navigation.
var OUT = "/sdcard/Download/socialai_autox_focus_probe.json";

function safe(name, fn) {
    try {
        return {ok: true, value: fn()};
    } catch (e) {
        return {ok: false, error: String(e)};
    }
}

var report = {schema_version: 1, generated_at_ms: Date.now(), checks: {}};
try {
    if (!auto.service) auto.waitFor();
    report.autoReady = !!auto.service;
} catch (e) {
    report.autoError = String(e);
}

report.checks.constants = safe("constants", function() {
    var Info = android.view.accessibility.AccessibilityNodeInfo;
    return {
        ACTION_SET_TEXT: Info.ACTION_SET_TEXT,
        ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE:
            Info.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE
    };
});

report.checks.focusedNode = safe("focusedNode", function() {
    var root = auto.service ? auto.service.getRootInActiveWindow() : null;
    if (!root) return {root: false};
    var found = root.findFocus(
        android.view.accessibility.AccessibilityNodeInfo.FOCUS_INPUT
    );
    if (!found) return {root: true, focused: false};
    var cls = found.getClassName();
    var actions = Number(found.getActions());
    var setTextAction =
        android.view.accessibility.AccessibilityNodeInfo.ACTION_SET_TEXT;
    return {
        root: true,
        focused: true,
        className: cls ? String(cls) : null,
        editable: !!found.isEditable(),
        focusedSelf: !!found.isFocused(),
        actions: actions,
        supportsSetText: (actions & setTextAction) === setTextAction,
        text: found.getText() ? String(found.getText()) : null
    };
});

report.checks.setTextGlobal = safe("setTextGlobal", function() {
    return {kind: typeof setText};
});

files.write(OUT, JSON.stringify(report));
