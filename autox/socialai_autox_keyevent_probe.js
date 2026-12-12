// Harmless probe of AutoX press() signatures using KEYCODE_BACK (4).
var OUT = "/sdcard/Download/socialai_autox_keyevent_probe.json";

function probe(name, fn) {
    try {
        return {ok: true, value: fn()};
    } catch (e) {
        return {ok: false, error: String(e)};
    }
}

var report = {
    schema_version: 1,
    generated_at_ms: Date.now(),
    checks: {}
};
try {
    if (!auto.service) auto.waitFor();
    report.autoReady = !!auto.service;
} catch (e) {
    report.autoError = String(e);
}
report.checks.pressBackThreeOne = probe("press(4,0,1)", function() { press(4, 0, 1); return "called"; });
report.checks.pressBackThreeTwo = probe("press(4,1,1)", function() { press(4, 1, 1); return "called"; });
files.write(OUT, JSON.stringify(report));
