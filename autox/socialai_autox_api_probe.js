/*
 * Generate a device-backed API capability probe for AutoX v6.
 * This script only inspects API availability and writes one JSON file.
 */
var OUTPUT_PATH = "/sdcard/Download/socialai_autox_api_probe2.json";

function kindOf(getter) {
    try {
        var value = getter();
        return typeof value;
    } catch (error) {
        return "error:" + (error && error.name ? error.name : "Error");
    }
}

function main() {
    var probe = {
        "auto.waitFor": kindOf(function () { return auto.waitFor; }),
        "app.launch": kindOf(function () { return app.launch; }),
        "click": kindOf(function () { return click; }),
        "swipe": kindOf(function () { return swipe; }),
        "text": kindOf(function () { return text; }),
        "desc": kindOf(function () { return desc; }),
        "className": kindOf(function () { return className; }),
        "selector.find": kindOf(function () {
            return text("socialai_api_probe_missing_control").find;
        }),
        "selector.findOnce": kindOf(function () {
            return text("socialai_api_probe_missing_control").findOnce;
        }),
        "selector.waitFor": kindOf(function () {
            return text("socialai_api_probe_missing_control").waitFor;
        }),
        "requestScreenCapture": kindOf(function () { return requestScreenCapture; }),
        "captureScreen": kindOf(function () { return captureScreen; }),
        "images.save": kindOf(function () { return images.save; }),
        "currentActivity": kindOf(function () { return currentActivity; }),
        "currentPackage": kindOf(function () { return currentPackage; }),
        "files.read": kindOf(function () { return files.read; }),
        "files.write": kindOf(function () { return files.write; }),
        "files.ensureDir": kindOf(function () { return files.ensureDir; }),
        "sleep": kindOf(function () { return sleep; })
    };
    files.write(OUTPUT_PATH, JSON.stringify(probe));
}

main();
