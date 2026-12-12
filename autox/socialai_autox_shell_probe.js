// Read-only probe of the installed AutoX 6.5.5 shell/context interfaces.
// It writes a structured JSON report to shared storage and performs no UI
// action, no settings mutation, no launch, and no publication-related work.
var OUT = "/sdcard/Download/socialai_autox_shell_probe.json";

function safe(name, fn) {
    try {
        return {ok: true, value: fn()};
    } catch (e) {
        return {ok: false, error: String(e)};
    }
}

function resultOf(command) {
    return safe(command, function() {
        var out = shell(command, false);
        if (out && typeof out === "object") {
            return {
                result: out.result === undefined ? null : String(out.result),
                stdout: out.stdout === undefined ? null : String(out.stdout),
                stderr: out.stderr === undefined ? null : String(out.stderr),
                exitCode: out.exitCode === undefined ? null : out.exitCode
            };
        }
        return {result: out === null || out === undefined ? null : String(out)};
    });
}

var report = {
    schema_version: 1,
    generated_at_ms: Date.now(),
    package: safe("package", function() { return String(context.getPackageName()); }),
    shellKind: typeof shell,
    commands: {},
    settings: {}
};

report.commands.id = resultOf("id");
report.commands.settingsAccelerometer = resultOf(
    "settings get system accelerometer_rotation"
);
report.commands.settingsUser = resultOf("settings get system user_rotation");
report.commands.dumpsysWindow = resultOf("dumpsys window | grep -i mCurrentFocus");
report.commands.resolveAutoX = resultOf(
    "cmd package resolve-activity --brief -a android.intent.action.MAIN " +
    "-c android.intent.category.LAUNCHER -p org.autojs.autoxjs.v6"
);

report.settings.accelerometer = safe("Settings.System.getInt", function() {
    return android.provider.Settings.System.getInt(
        context.getContentResolver(), "accelerometer_rotation", -1
    );
});
report.settings.userRotation = safe("Settings.System.getInt", function() {
    return android.provider.Settings.System.getInt(
        context.getContentResolver(), "user_rotation", -1
    );
});
report.settings.canWrite = safe("Settings.System.canWrite", function() {
    return android.provider.Settings.System.canWrite(context);
});

files.write(OUT, JSON.stringify(report));
