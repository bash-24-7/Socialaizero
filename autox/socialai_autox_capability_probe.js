// Read-only capability probe for the installed AutoX 6.5.5 runtime.
// Writes a structured JSON report to shared storage. No UI action is performed.
var OUT = "/sdcard/Download/socialai_autox_capability_probe2.json";

function kind(name) {
    try {
        return typeof eval(name);
    } catch (e) {
        return "unavailable";
    }
}

function call(name, args) {
    try {
        var fn = eval(name);
        if (typeof fn !== "function") {
            return {ok: false, error_code: "NOT_A_FUNCTION"};
        }
        return {ok: true, value: fn.apply(null, args || [])};
    } catch (e) {
        return {ok: false, error_code: "CALL_FAILED", message: String(e)};
    }
}

var report = {
    schema_version: 1,
    generated_at_ms: Date.now(),
    package: String(context.getPackageName ? context.getPackageName() : "unknown"),
    APIs: {
        "auto.waitFor": kind("auto.waitFor"),
        "app.launch": kind("app.launch"),
        "app.launchApp": kind("app.launchApp"),
        "click": kind("click"),
        "swipe": kind("swipe"),
        "sleep": kind("sleep"),
        "keyevent": kind("keyevent"),
        "press": kind("press"),
        "input.text": kind("input.text"),
        "input.keyevent": kind("input.keyevent"),
        "text": kind("text"),
        "desc": kind("desc"),
        "className": kind("className"),
        "currentPackage": kind("currentPackage"),
        "currentActivity": kind("currentActivity"),
        "captureScreen": kind("captureScreen"),
        "requestScreenCapture": kind("requestScreenCapture"),
        "images.save": kind("images.save"),
        "files.read": kind("files.read"),
        "files.write": kind("files.write"),
        "files.ensureDir": kind("files.ensureDir"),
        "setText": kind("setText"),
        "shell": kind("shell"),
        "threads": kind("threads"),
        "events": kind("events"),
        "http": kind("http")
    },
    device: {
        wakeUp: kind("device.wakeUp"),
        isScreenOn: kind("device.isScreenOn"),
        sleep: kind("device.sleep")
    },
    current: {
        package: call("currentPackage", []),
        activity: call("currentActivity", [])
    },
    java: {}
};

try {
    var pm = context.getSystemService(context.POWER_MANAGER);
    report.java.powerManagerAvailable = !!pm;
    report.java.isInteractive = pm ? !!pm.isInteractive() : null;
} catch (e) {
    report.java.powerManagerError = String(e);
}

try {
    var km = context.getSystemService(context.KEYGUARD_SERVICE);
    report.java.keyguardManagerAvailable = !!km;
    report.java.keyguardLocked = km ? !!km.isKeyguardLocked() : null;
    report.java.keyguardSecure = km ? !!km.isKeyguardSecure() : null;
} catch (e) {
    report.java.keyguardError = String(e);
}

try {
    var cm = context.getSystemService(context.CONNECTIVITY_SERVICE);
    var info = cm ? cm.getActiveNetworkInfo() : null;
    report.java.connectivityManagerAvailable = !!cm;
    report.java.networkConnected = info ? !!info.isConnected() : false;
    report.java.networkType = info ? String(info.getTypeName()) : null;
} catch (e) {
    report.java.connectivityError = String(e);
}

try {
    var launchIntent = context.getPackageManager().getLaunchIntentForPackage(
        "com.facebook.pages.app"
    );
    report.java.mbsLaunchable = !!launchIntent;
} catch (e) {
    report.java.mbsLaunchError = String(e);
}

files.write(OUT, JSON.stringify(report));
