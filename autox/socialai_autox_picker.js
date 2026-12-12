/*
 * SocialAI-Zero bounded AutoX.js executor.
 *
 * This script never decides identity, evidence, caption, preflight or
 * publication. It executes only actions requested by the Python orchestrator
 * through socialai_autox_control.json and writes observations to
 * socialai_autox_result.json.
 */
var BRIDGE_ROOT = "/sdcard/Download/socialai_autox_bridge";
var TRANSACTION_PATH_PREFIX = "/sdcard/Download/socialai_autox_bridge/transactions/";
var REQUEST_NAME = "socialai_autox_request.json";
var RESULT_NAME = "socialai_autox_result.json";
var CONTROL_NAME = "socialai_autox_control.json";
var TRANSACTION_ROOT = null;
var REQUEST_PATH = null;
var RESULT_PATH = null;
var CONTROL_PATH = null;
var MBS_PACKAGE = "com.facebook.pages.app";
var PICKER_SOURCE = "mbs_composer_picker";
var PICKER_COMMAND = "attach_image";
var RESULT_SIGNATURE_VERSION = "hmac-sha256-result-v1";
var STAGED_SCRIPT_PATTERN = /^\/sdcard\/Download\/socialai_autox_bridge\/scripts\/socialai_autox_picker_[0-9a-f]{32}\.js$/;
var RESULT_MAX_SAFE_INTEGER = 9007199254740991;
var EXPECTED_LAUNCH_INTENT = {
    source: PICKER_SOURCE,
    package: MBS_PACKAGE,
    action: "android.intent.action.MAIN",
    category: "android.intent.category.LAUNCHER",
    flags: ["NEW_TASK", "CLEAR_TASK"]
};
var MBS_ROOT_ACTIVITIES = [
    "com.facebook.pages.app.MainActivity",
    "com.facebook.pages.bizapp_di.root.activity.BizAppRootActivity"
];
var MBS_COMPOSER_ACTIVITIES = [
    "com.facebook.pages.app.composer.activity.edit.base.BizComposerEditActivity"
];
var MBS_PICKER_ACTIVITIES = [
    "com.facebook.pages.app.composer.activity.mediapicker.BizMediaPickerActivity"
];
var CONTROL_ACTIONS = [
    "continue", "tap_bounds", "swipe_album", "swipe_grid", "tap_text",
    "select_bounds", "confirm", "finish", "handoff_release", "stop"
];
var CONTROL_PHASE_ACTIONS = {
    AUTOX_READY: ["continue"],
    MBS_READY: ["continue"],
    COMPOSER_READY: ["continue"],
    PICKER_READY: ["tap_bounds"],
    ALBUM_DROPDOWN_READY: ["tap_text", "swipe_album"],
    ALBUM_SELECTED: ["continue"],
    GRID_OBSERVATION: ["select_bounds", "swipe_grid"],
    IMAGE_SELECTED: ["confirm"],
    CONFIRMED: ["continue"],
    COMPOSER_PREVIEW: ["finish"],
    FINAL: ["handoff_release"],
    STOP: ["stop"]
};
var PICKER_REQUEST_KEYS = [
    "schema_version", "request_id", "source", "command", "operation", "guard",
    "launch_intent", "album", "canonical_export_path", "expected_filename",
    "expected_sha256", "expected_dimensions", "prepared_sequence",
    "max_album_swipes", "max_grid_swipes"
];

var REQUEST_ID = null;
var REQUEST_SOURCE = null;
var REQUEST_COMMAND = null;
var REQUEST_GUARD = null;
var CONTROL_SECRET = null;
var ACTIVE_CONTROL = null;
var EXPECTED_CONTROL_PHASE = null;
var CONSUMED_NONCES = {};
var STEP = 0;
var LAST_SCREENSHOT = null;
var LAST_SCREENSHOT_SHA256 = null;
var SCREENSHOT_RECORDS = {};
var SCREENSHOT_SEQUENCE = 0;
var LAST_ALBUM_CANDIDATES = [];
var LAST_THUMBNAILS = [];
var LAST_PREVIEW = null;
var SELECTION = {tapped: false, selected: false, confirmed: false, returned_to_composer: false};
var STAGED_SCRIPT_SOURCE = null;
var STAGED_SCRIPT_SHA256 = null;

// Tap target-semantics guard: never allow a tap on any UI node whose visible
// text or content description matches a submission/control verb. This is
// defense in depth beyond coordinate bounds checking.
var FORBIDDEN_TAP_TERMS = ["publish", "share", "schedule", "post", "next", "go live", "go_live", "submit", "caption"];


function _tapTargetForbidden(label) {
    if (!label) return false;
    var text = String(label || "").strip().toLowerCase();
    return FORBIDDEN_TAP_TERMS.indexOf(text) >= 0 || FORBIDDEN_TAP_TERMS.some(function(term) { return text.indexOf(term) >= 0; });
}

function prop(node, name) {
    try {
        var value = node[name]();
        return value == null ? "" : String(value);
    } catch (e) {
        return "";
    }
}

function boundsOf(node) {
    try {
        var b = node.bounds();
        if (!b) return null;
        var left = Number(b.left);
        var top = Number(b.top);
        var right = Number(b.right);
        var bottom = Number(b.bottom);
        if (!isFinite(left) || !isFinite(top) || !isFinite(right) || !isFinite(bottom)) return null;
        return [left, top, right, bottom];
    } catch (e) {
        return null;
    }
}

function collectNodes() {
    var out = [];
    var seen = {};
    var classes = [
        "android.widget.TextView",
        "android.widget.Button",
        "android.widget.ImageView",
        "android.widget.FrameLayout",
        "android.widget.RelativeLayout",
        // MBS composer controls (Create new content / Post / Reel / Media)
        // are exposed as ViewGroups, not TextViews.
        "android.view.ViewGroup",
        "android.view.View"
    ];
    for (var c = 0; c < classes.length; c++) {
        var nodes = [];
        try {
            nodes = className(classes[c]).find();
        } catch (e) {
            continue;
        }
        for (var i = 0; i < nodes.length && out.length < 500; i++) {
            var node = nodes[i];
            var bounds = boundsOf(node);
            var info = {
                text: prop(node, "text"),
                desc: prop(node, "desc"),
                cls: prop(node, "className"),
                id: prop(node, "id"),
                bounds: bounds,
                clickable: prop(node, "clickable") === "true",
                scrollable: prop(node, "scrollable") === "true"
            };
            var key = [info.text, info.desc, info.cls, JSON.stringify(bounds)].join("|");
            if (seen[key]) continue;
            seen[key] = true;
            out.push(info);
        }
    }
    return out;
}

function visibleTextNodes() {
    var out = [];
    var nodes = collectNodes();
    for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        var value = n.text || n.desc;
        if (!value || !n.bounds) continue;
        var width = n.bounds[2] - n.bounds[0];
        var height = n.bounds[3] - n.bounds[1];
        if (width < 30 || height < 24) continue;
        if (n.bounds[1] < 0 || n.bounds[3] > device.height + 10) continue;
        out.push({
            text: value,
            bounds: n.bounds,
            clickable: n.clickable,
            cls: n.cls
        });
    }
    return out;
}

function matchesText(value, words) {
    var text = String(value || "").toLowerCase();
    for (var i = 0; i < words.length; i++) {
        if (text.indexOf(String(words[i]).toLowerCase()) >= 0) return true;
    }
    return false;
}

function findNodeByWords(words, options) {
    var nodes = visibleTextNodes();
    var minY = options && options.minY ? options.minY : 0;
    var requireClickable = options && options.requireClickable;
    for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        if (node.bounds[1] < minY) continue;
        if (requireClickable && !node.clickable) continue;
        if (matchesText(node.text, words)) return node;
    }
    return null;
}

function matchesTextExact(value, words) {
    var text = String(value || "").trim().toLowerCase();
    for (var i = 0; i < words.length; i++) {
        if (text === String(words[i]).trim().toLowerCase()) return true;
    }
    return false;
}

function findNodeExact(words, options) {
    var nodes = visibleTextNodes();
    var minY = options && options.minY ? options.minY : 0;
    var requireClickable = options && options.requireClickable;
    for (var i = 0; i < nodes.length; i++) {
        var node = nodes[i];
        if (node.bounds[1] < minY) continue;
        if (requireClickable && !node.clickable) continue;
        if (matchesTextExact(node.text, words)) return node;
    }
    return null;
}

// MBS home also exposes "Create post" as a compact, non-clickable ViewGroup
// and the bottom nav as a clickable "Create new post" button. Accept only a
// bounded create-post phrase in the home composer-launch area; never infer a
// create action from an arbitrary "post" word elsewhere.
function homeCreatePostControl() {
    // HOME_CREATE_POST_FALLBACK
    var create = findNodeByWords(["create post"], {minY: 600, requireClickable: false});
    if (!create || !create.bounds) return null;
    var cyCreate = (create.bounds[1] + create.bounds[3]) / 2;
    if (!(cyCreate > 600 && cyCreate < 1100)) return null;
    return create;
}

function tapNode(node, label) {
    if (!mbsForegroundProof()) return false;
    if (!node || !node.bounds) return false;
    if (label && _tapTargetForbidden(label)) {
        return false;
    }
    var x = Math.floor((node.bounds[0] + node.bounds[2]) / 2);
    var y = Math.floor((node.bounds[1] + node.bounds[3]) / 2);
    click(x, y);
    return true;
}

function tapCreatePostControl(node) {
    if (!mbsForegroundProof()) return false;
    if (!activityIsAllowed(observedActivity(), MBS_ROOT_ACTIVITIES)) return false;
    // The launcher's exact "Post" label is a content-type choice inside the
    // observed "Create new content" sheet, not the composer's Publish/Post
    // submission control. Require that structural context before tapping.
    if (!node || !node.bounds || !matchesTextExact(node.text, ["post"])) return false;
    if (!findNodeExact(["create new content"], {minY: 1200})) return false;
    var x = Math.floor((node.bounds[0] + node.bounds[2]) / 2);
    var y = Math.floor((node.bounds[1] + node.bounds[3]) / 2);
    click(x, y);
    return true;
}

function tapHomeCreatePostControl(node) {
    if (!mbsForegroundProof()) return false;
    if (!activityIsAllowed(observedActivity(), MBS_ROOT_ACTIVITIES)) return false;
    if (!node || !node.bounds) return false;
    if (!matchesTextExact(node.text, ["create post", "create a post", "new post"])) {
        return false;
    }
    var x = Math.floor((node.bounds[0] + node.bounds[2]) / 2);
    var y = Math.floor((node.bounds[1] + node.bounds[3]) / 2);
    click(x, y);
    return true;
}

function tapBounds(bounds) {
    if (!bounds || bounds.length < 4) return false;
    var x = Math.floor((Number(bounds[0]) + Number(bounds[2])) / 2);
    var y = Math.floor((Number(bounds[1]) + Number(bounds[3])) / 2);
    click(x, y);
    return true;
}

// The album popup exposes rows whose content-description starts with
// "Select album,". This is a structural marker: grid thumbnails never have
// it, so it cannot be confused with the closed picker.
function albumListObservable() {
    var nodes = collectNodes();
    for (var i = 0; i < nodes.length; i++) {
        var desc = String(nodes[i].desc || "").trim().toLowerCase();
        if (desc.indexOf("select album,") === 0 && nodes[i].bounds) return true;
    }
    return false;
}

// The Gallery arrow is a few pixels wide. Try bounded offsets around the
// OCR-derived center and stop only when the album popup is structurally
// observable. A text match alone is insufficient: the closed picker also
// exposes Gallery-related labels.
function openAlbumDropdown(bounds) {
    if (!mbsForegroundProof()) return false;
    if (!activityIsAllowed(observedActivity(), MBS_PICKER_ACTIVITIES)) return false;
    if (!bounds || bounds.length < 4) return false;
    var cx = Math.floor((Number(bounds[0]) + Number(bounds[2])) / 2);
    var cy = Math.floor((Number(bounds[1]) + Number(bounds[3])) / 2);
    var offsets = [0, 8, -8, 16];
    for (var i = 0; i < offsets.length; i++) {
        click(cx + offsets[i], cy);
        sleep(1000);
        if (albumListObservable()) return true;
    }
    return false;
}

function screenshot(name) {
    try {
        var image = captureScreen();
        var evidenceRoot = (TRANSACTION_ROOT || BRIDGE_ROOT) + "/evidence";
        files.ensureDir(evidenceRoot);
        SCREENSHOT_SEQUENCE += 1;
        var safeName = String(name || "observation").replace(/[^A-Za-z0-9_.-]/g, "_");
        var path = evidenceRoot + "/" + safeName + "_" + Date.now() + "_" +
            SCREENSHOT_SEQUENCE + ".png";
        images.save(image, path);
        if (image.recycle) image.recycle();
        var digest = sha256File(path);
        if (!/^[0-9a-f]{64}$/.test(digest)) return null;
        LAST_SCREENSHOT = path;
        LAST_SCREENSHOT_SHA256 = digest;
        SCREENSHOT_RECORDS[safeName] = {path: path, sha256: digest};
        return path;
    } catch (e) {
        LAST_SCREENSHOT = null;
        LAST_SCREENSHOT_SHA256 = null;
        return null;
    }
}

function copyScreenshotRecord(sourceName, targetName) {
    var source = SCREENSHOT_RECORDS[sourceName];
    if (!source || !source.path || !source.sha256) return false;
    SCREENSHOT_RECORDS[targetName] = {
        path: source.path,
        sha256: source.sha256
    };
    return true;
}

function writeResult(stage, extra) {
    // A result without the private per-request secret cannot be
    // authenticated and therefore must never be emitted as an accepted
    // channel message.
    if (!CONTROL_SECRET) return null;
    STEP += 1;
    var result = {
        request_id: REQUEST_ID,
        source: REQUEST_SOURCE,
        command: REQUEST_COMMAND,
        guard: REQUEST_GUARD,
        canonical_export_path: REQUEST_GUARD ? REQUEST_GUARD.canonical_export_path : null,
        expected_filename: REQUEST_GUARD ? REQUEST_GUARD.expected_filename : null,
        expected_sha256: REQUEST_GUARD ? REQUEST_GUARD.expected_sha256 : null,
        expected_dimensions: REQUEST_GUARD ? REQUEST_GUARD.expected_dimensions : null,
        script_source: STAGED_SCRIPT_SOURCE,
        script_sha256: STAGED_SCRIPT_SHA256,
        step: STEP,
        stage: stage,
        captured_at: Math.floor(Date.now() / 1000),
        activity: observedActivity(),
        activity_raw: currentActivitySafe(),
        screenshot: LAST_SCREENSHOT,
        screenshot_sha256: LAST_SCREENSHOT_SHA256,
        album_candidates: LAST_ALBUM_CANDIDATES,
        thumbnails: LAST_THUMBNAILS,
        preview: LAST_PREVIEW,
        selection: SELECTION
    };
    if (extra) {
        for (var key in extra) {
            if (extra.hasOwnProperty(key)) result[key] = extra[key];
        }
    }
    signResult(result);
    files.write(RESULT_PATH, JSON.stringify(result));
    return result;
}

function currentActivitySafe() {
    try {
        return currentActivity();
    } catch (e) {
        return "";
    }
}

function packageSafe() {
    try {
        return currentPackage();
    } catch (e) {
        return "";
    }
}

function canonicalActivityComponent(value) {
    var raw = String(value || "").trim();
    var slash = raw.indexOf("/");
    if (slash <= 0 || slash === raw.length - 1) return "";
    var packageName = raw.substring(0, slash).trim();
    var activityClass = raw.substring(slash + 1).trim();
    if (!/^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$/.test(packageName)) {
        return "";
    }
    if (!/^\.?[A-Za-z_$][A-Za-z0-9_.$]*$/.test(activityClass)) return "";
    if (activityClass.charAt(0) === ".") {
        activityClass = packageName + activityClass;
    } else if (activityClass.indexOf(".") < 0) {
        activityClass = packageName + "." + activityClass;
    }
    return packageName + "/" + activityClass;
}

function activityPackage() {
    var component = canonicalActivityComponent(currentActivitySafe());
    if (!component) return "";
    return component.substring(0, component.indexOf("/"));
}

function activityIsAllowed(value, allowedActivities) {
    var component = canonicalActivityComponent(value);
    if (!component) return false;
    var slash = component.indexOf("/");
    // The class allowlist is exact, and the component package must also be
    // the reviewed MBS application package. A matching class name under a
    // different package is never an MBS activity.
    if (component.substring(0, slash) !== MBS_PACKAGE) return false;
    var activityClass = component.substring(slash + 1);
    for (var i = 0; i < allowedActivities.length; i++) {
        if (activityClass === allowedActivities[i]) return true;
    }
    return false;
}

// MBS foreground proof requires both the current package and the package
// component of the current activity. UI labels alone are never sufficient.
function mbsForegroundProof() {
    return (
        String(packageSafe() || "") === MBS_PACKAGE &&
        activityPackage() === MBS_PACKAGE
    );
}

function androidContext() {
    try {
        if (typeof context !== "undefined" && context) return context;
        if (typeof activity !== "undefined" && activity) return activity;
    } catch (e) {}
    return null;
}

function launchIntentEqual(value) {
    if (!value || typeof value !== "object") return false;
    var keys = controlKeys(value);
    if (keys.length !== 5) return false;
    if (value.source !== EXPECTED_LAUNCH_INTENT.source ||
        value.package !== EXPECTED_LAUNCH_INTENT.package ||
        value.action !== EXPECTED_LAUNCH_INTENT.action ||
        value.category !== EXPECTED_LAUNCH_INTENT.category) return false;
    if (!value.flags || value.flags.length !== EXPECTED_LAUNCH_INTENT.flags.length) return false;
    for (var i = 0; i < value.flags.length; i++) {
        if (value.flags[i] !== EXPECTED_LAUNCH_INTENT.flags[i]) return false;
    }
    return true;
}

// Resolve the installed launcher Activity and start that exact ComponentName.
// The implicit ``app.launch(package)`` route is never used: the request binds
// the package, action, category, flags and source before this function runs.
function launchMbsExplicit() {
    var ctx = androidContext();
    if (!ctx) return "ANDROID_CONTEXT_UNAVAILABLE";
    try {
        var manager = ctx.getPackageManager();
        var launchIntent = manager ? manager.getLaunchIntentForPackage(MBS_PACKAGE) : null;
        var component = launchIntent ? launchIntent.getComponent() : null;
        if (!component || String(component.getPackageName()) !== MBS_PACKAGE) {
            return "MBS_LAUNCH_COMPONENT_NOT_FOUND";
        }
        if (
            String(launchIntent.getAction() || "") !== EXPECTED_LAUNCH_INTENT.action ||
            !launchIntent.hasCategory(android.content.Intent.CATEGORY_LAUNCHER)
        ) {
            return "MBS_LAUNCH_INTENT_INVALID";
        }
        // Build a fresh intent instead of cloning the resolved intent so no
        // unverified data URI, extra, category or flag can cross the source
        // boundary. The component was resolved from the installed package.
        var explicitIntent = new android.content.Intent(EXPECTED_LAUNCH_INTENT.action);
        explicitIntent.addCategory(android.content.Intent.CATEGORY_LAUNCHER);
        explicitIntent.setComponent(component);
        explicitIntent.setPackage(MBS_PACKAGE);
        explicitIntent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
        explicitIntent.addFlags(android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK);
        ctx.startActivity(explicitIntent);
        return null;
    } catch (e) {
        return "MBS_EXPLICIT_LAUNCH_FAILED";
    }
}

// A package name alone is not proof that MBS is foreground: a stale screen
// capture or an interrupted launch can leave Termux visible while AutoX still
// reports com.facebook.pages.app. Require at least one strong MBS UI marker
// before tapping any home control.
function mbsUiObservable() {
    if (!mbsForegroundProof()) return false;
    var nodes = [];
    try {
        nodes = visibleTextNodes();
    } catch (e) {
        nodes = [];
    }
    var text = "";
    for (var i = 0; i < nodes.length; i++) {
        text += String(nodes[i].text || "") + " ";
    }
    var lower = text.toLowerCase();
    return (
        lower.indexOf("create new content") >= 0 ||
        lower.indexOf("create post") >= 0 ||
        (lower.indexOf("post") >= 0 && lower.indexOf("reel") >= 0) ||
        lower.indexOf("photo/video") >= 0 ||
        lower.indexOf("add photo") >= 0 ||
        lower.indexOf("gallery") >= 0 ||
        lower.indexOf("album") >= 0
    );
}

function waitForMbsUi(timeoutMs) {
    var deadline = Date.now() + (timeoutMs || 20000);
    while (Date.now() < deadline) {
        if (mbsUiObservable()) return true;
        sleep(250);
    }
    return false;
}

// AutoX may occasionally expose a view class rather than a component. Such a
// value cannot prove which package is foreground and is intentionally not
// promoted into a synthetic MBS activity.
function observedActivity() {
    var raw = String(currentActivitySafe() || "").trim();
    if (activityPackage() === MBS_PACKAGE) return raw;
    return "";
}

function writeFailure(code, message) {
    writeResult("FAILED", {error_code: code, message: String(message || "")});
}

function guardsEqual(left, right) {
    if (!left || !right) return false;
    var keys = [
        "request_id", "source", "command", "package", "album",
        "canonical_export_path", "expected_filename", "expected_sha256",
        "expected_dimensions"
    ];
    var leftKeys = controlKeys(left);
    var rightKeys = controlKeys(right);
    if (leftKeys.length !== keys.length || rightKeys.length !== keys.length) {
        return false;
    }
    for (var k = 0; k < leftKeys.length; k++) {
        if (keys.indexOf(leftKeys[k]) < 0) return false;
    }
    for (var i = 0; i < keys.length; i++) {
        if (keys[i] === "expected_dimensions") {
            var leftDimensions = left[keys[i]] || [];
            var rightDimensions = right[keys[i]] || [];
            if (!leftDimensions || !rightDimensions ||
                leftDimensions.length !== 2 || rightDimensions.length !== 2 ||
                Number(leftDimensions[0]) !== Number(rightDimensions[0]) ||
                Number(leftDimensions[1]) !== Number(rightDimensions[1])) return false;
        } else if (String(left[keys[i]] || "") !== String(right[keys[i]] || "")) {
            return false;
        }
    }
    return true;
}

function validControlBounds(bounds) {
    if (!bounds || !bounds.length || bounds.length !== 4) return false;
    var values = [];
    for (var i = 0; i < 4; i++) {
        var value = Number(bounds[i]);
        if (!isFinite(value) || Math.floor(value) !== value) return false;
        values.push(value);
    }
    return values[0] >= 0 && values[0] < values[2] &&
        values[1] >= 0 && values[1] < values[3] &&
        values[2] <= 10000 && values[3] <= 10000;
}

function controlKeys(control) {
    var keys = [];
    for (var key in control) {
        if (control.hasOwnProperty(key)) keys.push(key);
    }
    return keys;
}

function onlyKeys(control, allowed) {
    var keys = controlKeys(control);
    for (var i = 0; i < keys.length; i++) {
        if (allowed.indexOf(keys[i]) < 0) return false;
    }
    return true;
}

function validControlPayload(control, phase) {
    var action = String(control.action || "");
    var common = [
        "request_id", "source", "command", "guard", "action", "phase",
        "issued_at_ms", "nonce", "signature", "signature_version", "consumed"
    ];
    var allowedActions = CONTROL_PHASE_ACTIONS[String(phase || "")] || [];
    if (allowedActions.indexOf(action) < 0) return false;
    if (action === "continue" || action === "finish" ||
        action === "handoff_release" || action === "stop") {
        return onlyKeys(control, common);
    }
    if (action === "tap_bounds") {
        return onlyKeys(control, common.concat(["semantic", "bounds"])) &&
            String(control.semantic || "") === "album_dropdown" &&
            validControlBounds(control.bounds) &&
            Number(control.bounds[1]) >= 900 &&
            Number(control.bounds[1]) < 1600 &&
            Number(control.bounds[3]) <= 1650 &&
            Number(control.bounds[2]) - Number(control.bounds[0]) <= 240 &&
            Number(control.bounds[3]) - Number(control.bounds[1]) <= 140;
    }
    if (action === "tap_text") {
        return onlyKeys(control, common.concat(["semantic", "text"])) &&
            String(control.semantic || "") === "album_select" &&
            String(control.text || "") === "SocialAI-Zero";
    }
    if (action === "select_bounds") {
        return onlyKeys(control, common.concat(["semantic", "bounds", "thumbnail_id"])) &&
            String(control.semantic || "") === "image_select" &&
            validControlBounds(control.bounds) &&
            Number(control.bounds[1]) >= 700 &&
            Number(control.bounds[3]) <= 2200 &&
            !!String(control.thumbnail_id || "");
    }
    if (action === "confirm") {
        return onlyKeys(control, common.concat(["semantic"])) &&
            String(control.semantic || "") === "picker_done";
    }
    if (action === "swipe_album") {
        return onlyKeys(control, common.concat(["direction", "start", "end"])) &&
            String(control.direction || "") === "up" &&
            Number(control.start[0]) === 320 && Number(control.start[1]) === 1780 &&
            Number(control.end[0]) === 320 && Number(control.end[1]) === 1420;
    }
    if (action === "swipe_grid") {
        return onlyKeys(control, common.concat(["direction", "start", "end"])) &&
            String(control.direction || "") === "up" &&
            Number(control.start[0]) === 540 && Number(control.start[1]) === 2000 &&
            Number(control.end[0]) === 540 && Number(control.end[1]) === 1450;
    }
    return false;
}

function guardFingerprint(guard) {
    if (!guard || !guard.expected_dimensions) return "";
    var dimensions = guard.expected_dimensions;
    if (!dimensions || dimensions.length !== 2) return "";
    return [
        String(guard.request_id || ""),
        String(guard.source || ""),
        String(guard.command || ""),
        String(guard.package || ""),
        String(guard.album || ""),
        String(guard.canonical_export_path || ""),
        String(guard.expected_filename || ""),
        String(guard.expected_sha256 || "").toLowerCase(),
        Number(dimensions[0]) + "x" + Number(dimensions[1])
    ].join("|");
}

function controlPayloadFingerprint(control) {
    var parts = [];
    var keys = [
        "semantic", "text", "bounds", "thumbnail_id", "direction", "start", "end"
    ];
    for (var i = 0; i < keys.length; i++) {
        var key = keys[i];
        if (!control.hasOwnProperty(key)) continue;
        var value = control[key];
        if (Object.prototype.toString.call(value) === "[object Array]") {
            value = value.join(",");
        }
        parts.push(key + "=" + String(value));
    }
    return parts.join("|");
}

function controlSigningMessage(control) {
    return [
        "hmac-sha256-v1",
        String(control.request_id || ""),
        String(control.source || ""),
        String(control.phase || ""),
        String(control.action || ""),
        String(control.nonce || ""),
        String(control.issued_at_ms || ""),
        guardFingerprint(control.guard),
        controlPayloadFingerprint(control)
    ].join("\n");
}

function bytesToHex(bytes) {
    var output = "";
    for (var i = 0; i < bytes.length; i++) {
        var value = Number(bytes[i]) & 0xff;
        var pair = value.toString(16);
        if (pair.length < 2) pair = "0" + pair;
        output += pair;
    }
    return output;
}

function sha256Bytes(bytes) {
    try {
        var digest = java.security.MessageDigest.getInstance("SHA-256");
        return bytesToHex(digest.digest(bytes));
    } catch (e) {
        return "";
    }
}

function sha256Text(value) {
    try {
        var bytes = new java.lang.String(String(value || "")).getBytes("UTF-8");
        return sha256Bytes(bytes);
    } catch (e) {
        return "";
    }
}

function sha256File(path) {
    try {
        var bytes = files.readBytes(path);
        if (!bytes) return "";
        return sha256Bytes(bytes);
    } catch (e) {
        return "";
    }
}

// Read and hash the one unique staged file named by the launch intent. The
// script removes it immediately after the read; Python also removes it at
// flow completion as a fallback.
function verifyStagedScriptSource() {
    var source = null;
    var expected = null;
    try {
        if (typeof intent !== "undefined" && intent && intent.getStringExtra) {
            source = intent.getStringExtra("script_source");
            expected = intent.getStringExtra("script_sha256");
        }
    } catch (e) {}
    source = String(source || "");
    expected = String(expected || "").toLowerCase();
    if (!STAGED_SCRIPT_PATTERN.test(source)) {
        return "AUTOX_STAGED_SCRIPT_SOURCE_INVALID";
    }
    if (!/^[0-9a-f]{64}$/.test(expected)) {
        return "AUTOX_STAGED_SCRIPT_HASH_INVALID";
    }
    var content = null;
    try {
        content = files.readBytes(source);
    } catch (e) {
        return "AUTOX_STAGED_SCRIPT_READ_FAILED";
    }
    var actual = sha256Bytes(content);
    if (!actual || actual !== expected) {
        return "AUTOX_STAGED_SCRIPT_INTEGRITY_MISMATCH";
    }
    STAGED_SCRIPT_SOURCE = source;
    STAGED_SCRIPT_SHA256 = actual;
    try {
        files.remove(source);
    } catch (e) {}
    return null;
}

function hmacSha256(secret, message) {
    try {
        var mac = javax.crypto.Mac.getInstance("HmacSHA256");
        var secretBytes = new java.lang.String(secret).getBytes("UTF-8");
        var key = new javax.crypto.spec.SecretKeySpec(secretBytes, "HmacSHA256");
        mac.init(key);
        var messageBytes = new java.lang.String(message).getBytes("UTF-8");
        return bytesToHex(mac.doFinal(messageBytes));
    } catch (e) {
        return "";
    }
}

function assertNoUnpairedSurrogate(value) {
    if (typeof value === "string") {
        for (var i = 0; i < value.length; i++) {
            var code = value.charCodeAt(i);
            if (code >= 0xD800 && code <= 0xDBFF) {
                if (i + 1 >= value.length) {
                    throw new Error("AUTOX_RESULT_SURROGATE_INVALID");
                }
                var low = value.charCodeAt(i + 1);
                if (low < 0xDC00 || low > 0xDFFF) {
                    throw new Error("AUTOX_RESULT_SURROGATE_INVALID");
                }
                i += 1;
            } else if (code >= 0xDC00 && code <= 0xDFFF) {
                throw new Error("AUTOX_RESULT_SURROGATE_INVALID");
            }
        }
        return;
    }
    if (Object.prototype.toString.call(value) === "[object Array]") {
        for (var arrayIndex = 0; arrayIndex < value.length; arrayIndex++) {
            assertNoUnpairedSurrogate(value[arrayIndex]);
        }
        return;
    }
    if (value && typeof value === "object") {
        var keys = Object.keys(value);
        for (var keyIndex = 0; keyIndex < keys.length; keyIndex++) {
            assertNoUnpairedSurrogate(keys[keyIndex]);
            assertNoUnpairedSurrogate(value[keys[keyIndex]]);
        }
    }
}

// Deterministic JSON shared byte-for-byte with Python's
// publishing.autox_mbs_picker.canonical_result_json. Object keys use the
// JavaScript default UTF-16 code-unit order, arrays retain observed order,
// and numbers are restricted to JSON-safe integers so Python/JavaScript
// floating-point formatting can never diverge.
function canonicalResultJson(value) {
    if (value === null) return "null";
    if (typeof value === "boolean") return value ? "true" : "false";
    if (typeof value === "number") {
        if (!isFinite(value) || Math.floor(value) !== value ||
            Math.abs(value) > RESULT_MAX_SAFE_INTEGER) {
            throw new Error("AUTOX_RESULT_NUMBER_INVALID");
        }
        return String(value === 0 ? 0 : value);
    }
    if (typeof value === "string") {
        assertNoUnpairedSurrogate(value);
        return JSON.stringify(value);
    }
    if (Object.prototype.toString.call(value) === "[object Array]") {
        var arrayParts = [];
        for (var i = 0; i < value.length; i++) {
            arrayParts.push(canonicalResultJson(value[i]));
        }
        return "[" + arrayParts.join(",") + "]";
    }
    if (typeof value === "object") {
        var keys = Object.keys(value).sort();
        var objectParts = [];
        for (var k = 0; k < keys.length; k++) {
            var key = keys[k];
            assertNoUnpairedSurrogate(key);
            objectParts.push(
                JSON.stringify(key) + ":" + canonicalResultJson(value[key])
            );
        }
        return "{" + objectParts.join(",") + "}";
    }
    throw new Error("AUTOX_RESULT_VALUE_INVALID");
}

function signResult(result) {
    if (!CONTROL_SECRET) throw new Error("AUTOX_RESULT_SECRET_REQUIRED");
    var payload = {};
    var keys = Object.keys(result);
    for (var i = 0; i < keys.length; i++) {
        if (keys[i] !== "signature") payload[keys[i]] = result[keys[i]];
    }
    payload.signature_version = RESULT_SIGNATURE_VERSION;
    var message = RESULT_SIGNATURE_VERSION + "\n" + canonicalResultJson(payload);
    var signature = hmacSha256(CONTROL_SECRET, message);
    if (!/^[0-9a-f]{64}$/.test(signature)) {
        throw new Error("AUTOX_RESULT_SIGNATURE_FAILED");
    }
    result.signature_version = RESULT_SIGNATURE_VERSION;
    result.signature = signature;
    return result;
}

function controlSignatureValid(control) {
    if (!CONTROL_SECRET || String(control.signature_version || "") !== "hmac-sha256-v1") {
        return false;
    }
    var actual = hmacSha256(CONTROL_SECRET, controlSigningMessage(control));
    var supplied = String(control.signature || "").toLowerCase();
    if (!/^[0-9a-f]{64}$/.test(supplied) || !actual) return false;
    if (actual.length !== supplied.length) return false;
    var mismatch = 0;
    for (var i = 0; i < actual.length; i++) {
        mismatch |= actual.charCodeAt(i) ^ supplied.charCodeAt(i);
    }
    return mismatch === 0;
}

function waitControl(timeoutMs, phase) {
    var effectivePhase = String(phase || EXPECTED_CONTROL_PHASE || "");
    var deadline = Date.now() + (timeoutMs || 60000);
    while (Date.now() < deadline) {
        var control = null;
        if (files.exists(CONTROL_PATH)) {
            try {
                control = JSON.parse(files.read(CONTROL_PATH));
            } catch (e) {
                // A partially written or malformed control is never executed.
                // Wait for the atomic replacement instead.
                control = null;
            }
        }
        if (control && control.request_id === REQUEST_ID && !control.consumed) {
            var now = Date.now();
            var issued = Number(control.issued_at_ms);
            var fresh = isFinite(issued) && issued <= now + 5000 && issued >= now - 15000;
            var phaseExact = String(control.action || "") === "stop"
                ? String(control.phase || "") === "STOP"
                : String(control.phase || "") === effectivePhase;
            var nonce = String(control.nonce || "");
            var exact = control.source === PICKER_SOURCE &&
                control.command === control.action &&
                CONTROL_ACTIONS.indexOf(String(control.action || "")) >= 0 &&
                guardsEqual(control.guard, REQUEST_GUARD) &&
                !!nonce && !CONSUMED_NONCES[nonce] && fresh && phaseExact &&
                validControlPayload(control, String(control.action || "") === "stop"
                    ? "STOP" : effectivePhase) &&
                controlSignatureValid(control);
            if (!exact) {
                writeFailure(
                    "AUTOX_CONTROL_GUARD_INVALID",
                    "control request/phase/action/guard/signature did not match"
                );
                throw new Error("AUTOX_CONTROL_GUARD_INVALID");
            }
            CONSUMED_NONCES[nonce] = true;
            control.consumed = true;
            files.write(CONTROL_PATH, JSON.stringify(control));
            ACTIVE_CONTROL = control;
            return control;
        }
        // A foreign/stale request id is never executed. It is left unconsumed
        // so a cooperative stop can still reach the prior executor that owns
        // it. The Python side separately rejects foreign result envelopes.
        sleep(100);
    }
    return null;
}

function waitActivity(allowedActivities, timeoutMs) {
    var deadline = Date.now() + (timeoutMs || 15000);
    var last = "";
    while (Date.now() < deadline) {
        last = String(observedActivity());
        if (activityIsAllowed(last, allowedActivities)) return last;
        sleep(250);
    }
    // Return the last descriptive observation, never the raw view class.
    return last || currentActivitySafe();
}

function thumbnailCandidates() {
    var nodes = collectNodes();
    var out = [];
    var seen = {};
    for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        if (!n.bounds) continue;
        var width = n.bounds[2] - n.bounds[0];
        var height = n.bounds[3] - n.bounds[1];
        if (width < 60 || height < 60 || width > 600 || height > 600) continue;
        if (n.bounds[1] < 700) continue;
        var key = n.bounds.join(",");
        if (seen[key]) continue;
        seen[key] = true;
        out.push({id: "thumb-" + out.length, bounds: n.bounds, cls: n.cls, label: n.text || n.desc || ""});
    }
    return out;
}

function previewCandidates() {
    var nodes = collectNodes();
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        if (!n.bounds) continue;
        // The attached preview is rendered as an ImageView. Text nodes and
        // layout containers overlap it but are not the image itself, so they
        // must never be offered to the pixel matcher.
        if (String(n.cls).indexOf("ImageView") < 0) continue;
        var width = n.bounds[2] - n.bounds[0];
        var height = n.bounds[3] - n.bounds[1];
        if (width < 400 || height < 400) continue;
        if (n.bounds[1] < 100) continue;
        var ratio = width / height;
        if (ratio < 0.75 || ratio > 1.33) continue;
        out.push({id: "preview-" + out.length, bounds: n.bounds, cls: n.cls});
    }
    // If MBS exposes more than one large image (for example a clipped edge
    // thumbnail), choose the largest square-like ImageView. An empty list
    // fails closed in the Python matcher.
    out.sort(function (a, b) {
        var areaA = (a.bounds[2] - a.bounds[0]) * (a.bounds[3] - a.bounds[1]);
        var areaB = (b.bounds[2] - b.bounds[0]) * (b.bounds[3] - b.bounds[1]);
        return areaB - areaA;
    });
    return out;
}

function observeAlbums() {
    LAST_ALBUM_CANDIDATES = visibleTextNodes();
    return LAST_ALBUM_CANDIDATES;
}

function observeGrid() {
    LAST_THUMBNAILS = thumbnailCandidates();
    return LAST_THUMBNAILS;
}

function boundsEqual(left, right) {
    if (!left || !right || left.length !== 4 || right.length !== 4) return false;
    for (var i = 0; i < 4; i++) {
        if (Number(left[i]) !== Number(right[i])) return false;
    }
    return true;
}

// The Python-signed thumbnail id and exact bounds must still identify one
// node in a fresh live grid observation.
function findLiveThumbnail(thumbnailId, bounds) {
    var live = observeGrid();
    for (var i = 0; i < live.length; i++) {
        if (
            String(live[i].id || "") === String(thumbnailId || "") &&
            boundsEqual(live[i].bounds, bounds)
        ) {
            return live[i];
        }
    }
    return null;
}

function observePreview() {
    var candidates = previewCandidates();
    LAST_PREVIEW = candidates.length ? candidates[0] : null;
    return LAST_PREVIEW;
}

function requestIdValid(value) {
    var text = String(value || "");
    return /^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$/.test(text);
}

function finiteInteger(value) {
    var number = Number(value);
    return isFinite(number) && Math.floor(number) === number;
}

function validTransactionPaths(requestPath, resultPath, controlPath) {
    var requestPattern = /^\/sdcard\/Download\/socialai_autox_bridge\/transactions\/[A-Za-z0-9][A-Za-z0-9_-]{7,127}\/socialai_autox_request\.json$/;
    var resultPattern = /^\/sdcard\/Download\/socialai_autox_bridge\/transactions\/[A-Za-z0-9][A-Za-z0-9_-]{7,127}\/socialai_autox_result\.json$/;
    var controlPattern = /^\/sdcard\/Download\/socialai_autox_bridge\/transactions\/[A-Za-z0-9][A-Za-z0-9_-]{7,127}\/socialai_autox_control\.json$/;
    var request = String(requestPath || "");
    var result = String(resultPath || "");
    var control = String(controlPath || "");
    if (!requestPattern.test(request) || !resultPattern.test(result) ||
        !controlPattern.test(control)) return false;
    var requestParent = request.substring(0, request.lastIndexOf("/"));
    var resultParent = result.substring(0, result.lastIndexOf("/"));
    var controlParent = control.substring(0, control.lastIndexOf("/"));
    return requestParent === resultParent && requestParent === controlParent;
}

function transactionRequestId(requestPath) {
    var request = String(requestPath || "");
    if (request.indexOf(TRANSACTION_PATH_PREFIX) !== 0) return "";
    var relative = request.substring(TRANSACTION_PATH_PREFIX.length);
    var slash = relative.indexOf("/");
    if (slash <= 0 || relative.indexOf("/", slash + 1) >= 0) return "";
    var requestId = relative.substring(0, slash);
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$/.test(requestId)) return "";
    return requestId;
}

function validPickerRequest(request) {
    if (!request || !requestIdValid(request.request_id)) return false;
    var requestKeys = controlKeys(request);
    if (requestKeys.length !== PICKER_REQUEST_KEYS.length) return false;
    for (var keyIndex = 0; keyIndex < requestKeys.length; keyIndex++) {
        if (PICKER_REQUEST_KEYS.indexOf(requestKeys[keyIndex]) < 0) return false;
    }
    if (Number(request.schema_version) !== 2) return false;
    if (request.source !== PICKER_SOURCE || request.command !== PICKER_COMMAND) return false;
    if (request.operation !== PICKER_COMMAND) return false;
    if (String(request.album || "") !== "SocialAI-Zero") return false;
    if (!launchIntentEqual(request.launch_intent)) return false;
    var expectedFilename = String(request.expected_filename || "");
    if (!/^[A-Za-z0-9_.-]+$/.test(expectedFilename) ||
        expectedFilename === "." || expectedFilename === "..") return false;
    var expectedPath = "/storage/emulated/0/Pictures/SocialAI-Zero/" + expectedFilename;
    if (String(request.canonical_export_path || "") !== expectedPath) return false;
    if (!guardsEqual(request.guard, {
        request_id: request.request_id,
        source: PICKER_SOURCE,
        command: PICKER_COMMAND,
        package: MBS_PACKAGE,
        album: request.album,
        canonical_export_path: expectedPath,
        expected_filename: expectedFilename,
        expected_sha256: String(request.expected_sha256 || "").toLowerCase(),
        expected_dimensions: request.expected_dimensions
    })) return false;
    if (!/^[0-9a-fA-F]{64}$/.test(String(request.expected_sha256 || ""))) return false;
    if (!request.expected_dimensions || request.expected_dimensions.length !== 2) return false;
    var width = Number(request.expected_dimensions[0]);
    var height = Number(request.expected_dimensions[1]);
    if (!isFinite(width) || !isFinite(height) || width <= 0 || height <= 0) return false;
    if (Math.floor(width) !== width || Math.floor(height) !== height) return false;
    if (!request.prepared_sequence ||
        request.prepared_sequence.length !== 2 ||
        request.prepared_sequence[0] !== "IMAGE_PREPARED" ||
        request.prepared_sequence[1] !== "MEDIASTORE_VERIFIED") return false;
    if (!finiteInteger(request.max_album_swipes) ||
        request.max_album_swipes < 0 || request.max_album_swipes > 8) return false;
    if (!finiteInteger(request.max_grid_swipes) ||
        request.max_grid_swipes < 0 || request.max_grid_swipes > 8) return false;
    return true;
}

function main() {
    files.ensureDir(BRIDGE_ROOT);
    try {
        // The explicit RunIntentActivity must bind one unique request,
        // result, and control path from the same transaction. Falling back to
        // a guessed fixed path would make concurrent handoffs replace state.
        var requestPath = null;
        var resultPath = null;
        var controlPath = null;
        try {
            if (typeof intent !== "undefined" && intent && intent.getStringExtra) {
                requestPath = intent.getStringExtra("request");
                resultPath = intent.getStringExtra("result");
                controlPath = intent.getStringExtra("control");
            }
        } catch (e) {}
        if (!validTransactionPaths(requestPath, resultPath, controlPath)) {
            return;
        }
        TRANSACTION_ROOT = requestPath.substring(
            0, requestPath.lastIndexOf("/")
        );
        REQUEST_PATH = String(requestPath);
        RESULT_PATH = String(resultPath);
        CONTROL_PATH = String(controlPath);
        files.ensureDir(TRANSACTION_ROOT);
        try {
            if (typeof intent !== "undefined" && intent && intent.getStringExtra) {
                CONTROL_SECRET = intent.getStringExtra("control_secret");
            }
        } catch (e) {}
        if (!CONTROL_SECRET || !/^[0-9a-f]{64}$/.test(String(CONTROL_SECRET))) {
            writeFailure(
                "AUTOX_CONTROL_SECRET_REQUIRED",
                "launch intent did not carry the private request secret"
            );
            return;
        }
        var request = JSON.parse(files.read(REQUEST_PATH));
        if (String(request.request_id || "") !== transactionRequestId(REQUEST_PATH)) {
            writeFailure(
                "AUTOX_REQUEST_ID_MISMATCH",
                "request id did not match the unique transaction directory"
            );
            return;
        }
        if (!validPickerRequest(request)) {
            writeFailure(
                "AUTOX_REQUEST_GUARD_INVALID",
                "request id/source/command/guard did not match"
            );
            return;
        }
        REQUEST_ID = request.request_id;
        REQUEST_SOURCE = request.source;
        REQUEST_COMMAND = request.command;
        REQUEST_GUARD = request.guard;

        var stagedScriptError = verifyStagedScriptSource();
        if (stagedScriptError) {
            return writeFailure(
                stagedScriptError,
                "the exact staged picker script was not verified"
            );
        }

        auto.waitFor();
        var captureOk = false;
        try {
            captureOk = requestScreenCapture(false) === true;
        } catch (e) {
            captureOk = false;
        }
        if (!captureOk) {
            // Permission may already have been granted; captureScreen will
            // prove that. Do not fail on the request return value alone.
            try { captureOk = !!captureScreen(); } catch (e2) { captureOk = false; }
        }
        if (!captureOk) {
            writeFailure("SCREEN_CAPTURE_PERMISSION_REQUIRED", "AutoX screen capture was not authorized");
            return;
        }

        screenshot("ready");
        writeResult("AUTOX_READY");
        EXPECTED_CONTROL_PHASE = "AUTOX_READY";
        var control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped at AUTOX_READY");

        var launchError = launchMbsExplicit();
        if (launchError) {
            return writeFailure(launchError, "explicit MBS launch was rejected");
        }
        if (!waitForMbsUi(25000)) {
            return writeFailure(
                "MBS_UI_NOT_OBSERVABLE",
                "no MBS UI marker after launch; refusing to tap a stale screen"
            );
        }
        var activity = waitActivity(MBS_ROOT_ACTIVITIES, 20000);
        if (!activityIsAllowed(activity, MBS_ROOT_ACTIVITIES)) {
            return writeFailure(
                "MBS_ROOT_ACTIVITY_NOT_ALLOWED",
                "launch did not reach an exact reviewed MBS root activity"
            );
        }
        screenshot("mbs");
        writeResult("MBS_READY", {activity: activity});
        EXPECTED_CONTROL_PHASE = "MBS_READY";
        control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped at MBS_READY");

        activity = observedActivity();
        if (!mbsForegroundProof()) {
            return writeFailure(
                "MBS_FOREGROUND_NOT_PROVEN",
                "current package/activity did not prove MBS foreground"
            );
        }
        if (!activityIsAllowed(activity, MBS_COMPOSER_ACTIVITIES)) {
            // The MBS launcher often opens directly on the create-new-content
            // sheet. Detect it first; otherwise find an explicit create-post
            // control. "Post" is not itself clickable, so tap its bounds.
            var sheet = findNodeByWords(["create new content"], {minY: 1200});
            var sheetPost = findNodeExact(["post"], {minY: 1200});
            var sheetReel = findNodeExact(["reel"], {minY: 1200});
            if (!sheet && sheetPost && sheetReel) sheet = sheetPost;
            if (sheet) {
                // The structurally observed create-new-content sheet and the
                // exact "post" label are the bounded composer-opening action;
                // this is not the composer's final publication control.
                if (!sheetPost || !tapCreatePostControl(sheetPost)) {
                    return writeFailure(
                        "CREATE_NEW_CONTENT_SHEET_UNHANDLED",
                        "create-new-content sheet had no exact Post control"
                    );
                }
                activity = waitActivity(MBS_COMPOSER_ACTIVITIES, 20000);
            } else {
                var create = findNodeByWords(["create post", "create a post", "new post"], {requireClickable: true});
                if (!create) create = homeCreatePostControl();
                if (!create) return writeFailure("CREATE_POST_CONTROL_NOT_FOUND", "no create-post control");
                if (!tapHomeCreatePostControl(create)) {
                    return writeFailure("CREATE_POST_CONTROL_NOT_FOUND", "create-post control was forbidden");
                }
                activity = waitActivity(
                    MBS_ROOT_ACTIVITIES.concat(MBS_COMPOSER_ACTIVITIES), 20000
                );
                sheet = findNodeByWords(["create new content"], {minY: 1200});
                sheetPost = findNodeExact(["post"], {minY: 1200});
                if (sheet && sheetPost) {
                    if (!tapCreatePostControl(sheetPost)) {
                        return writeFailure(
                            "CREATE_NEW_CONTENT_SHEET_UNHANDLED",
                            "create-new-content sheet Post tap failed"
                        );
                    }
                    activity = waitActivity(
                        MBS_COMPOSER_ACTIVITIES, 20000
                    );
                }
            }
        }
        if (!activityIsAllowed(activity, MBS_COMPOSER_ACTIVITIES)) {
            return writeFailure(
                "MBS_COMPOSER_ACTIVITY_NOT_ALLOWED",
                "composer transition did not reach the exact reviewed activity"
            );
        }
        screenshot("composer");
        writeResult("COMPOSER_READY", {activity: activity});
        EXPECTED_CONTROL_PHASE = "COMPOSER_READY";
        control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped at COMPOSER_READY");

        if (!mbsForegroundProof() ||
            !activityIsAllowed(observedActivity(), MBS_COMPOSER_ACTIVITIES)) {
            return writeFailure(
                "MBS_FOREGROUND_NOT_PROVEN",
                "composer package or activity changed before the media control tap"
            );
        }
        var photo = findNodeExact([
            "photo/video", "add photo", "choose photo", "select photo", "media"
        ], {requireClickable: true});
        if (!photo) return writeFailure("PHOTO_VIDEO_CONTROL_NOT_FOUND", "no photo/video control");
        if (!tapNode(photo, photo.text)) {
            return writeFailure("PHOTO_VIDEO_CONTROL_NOT_FOUND", "photo/video control was forbidden");
        }
        activity = waitActivity(MBS_PICKER_ACTIVITIES, 20000);
        if (!activityIsAllowed(activity, MBS_PICKER_ACTIVITIES)) {
            return writeFailure(
                "MBS_PICKER_ACTIVITY_NOT_ALLOWED",
                "media control did not reach the exact reviewed picker activity"
            );
        }
        // The Gallery header and thumbnail grid render slightly after the
        // activity transition; wait before capturing evidence for OCR.
        sleep(1500);
        screenshot("picker");
        writeResult("PICKER_READY", {activity: activity});
        EXPECTED_CONTROL_PHASE = "PICKER_READY";
        control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped at PICKER_READY");

        // The Gallery dropdown is visible in screenshots but MBS does not
        // expose it as an accessibility node. Python derives its bounds from
        // OCR and supplies a bounded tap_bounds control.
        if (!control || control.action !== "tap_bounds" ||
            String(control.semantic || "") !== "album_dropdown") {
            return writeFailure(
                "ALBUM_DROPDOWN_CONTROL_REQUIRED",
                "expected OCR-derived Gallery dropdown bounds"
            );
        }
        if (!openAlbumDropdown(control.bounds)) {
            return writeFailure("ALBUM_DROPDOWN_TAP_FAILED", "album list not observable after bounded taps");
        }
        sleep(500);
        screenshot("album_dropdown");
        if (!albumListObservable()) {
            return writeFailure(
                "ALBUM_LIST_NOT_OBSERVABLE",
                "album popup disappeared before observation"
            );
        }
        observeAlbums();
        writeResult("ALBUM_DROPDOWN_READY");

        while (true) {
            EXPECTED_CONTROL_PHASE = "ALBUM_DROPDOWN_READY";
            control = waitControl();
            if (!control) return writeFailure("CONTROL_TIMEOUT", "album control timeout");
            if (control.action === "stop") return writeFailure("STOPPED", "stopped in album list");
            if (control.action === "tap_text" &&
                String(control.semantic || "") === "album_select") {
                if (!albumListObservable()) {
                    return writeFailure(
                        "ALBUM_LIST_NOT_OBSERVABLE",
                        "album popup dismissed before selection"
                    );
                }
                var target = null;
                var albumNodes = observeAlbums();
                for (var ai = 0; ai < albumNodes.length; ai++) {
                    if (albumNodes[ai].text === control.text) {
                        target = albumNodes[ai];
                        break;
                    }
                }
                // No exact live node means no tap. The signed control contains
                // no coordinates and therefore cannot fall back to a blind tap.
                if (!target) return writeFailure("ALBUM_TARGET_NOT_FOUND", String(control.text));
                if (!mbsForegroundProof() ||
                    !activityIsAllowed(observedActivity(), MBS_PICKER_ACTIVITIES)) {
                    return writeFailure(
                        "MBS_FOREGROUND_NOT_PROVEN",
                        "picker package or activity changed before album selection"
                    );
                }
                if (!tapNode(target, String(control.text || ""))) {
                    return writeFailure("ALBUM_TARGET_FORBIDDEN", String(control.text));
                }
                sleep(900);
                screenshot("album_selected");
                writeResult("ALBUM_SELECTED", {album: control.text});
                break;
            }
            if (control.action === "swipe_album") {
                var fromAlbum = control.start || [540, 1900];
                var toAlbum = control.end || [540, 1350];
                swipe(
                    Number(fromAlbum[0]), Number(fromAlbum[1]),
                    Number(toAlbum[0]), Number(toAlbum[1]), 450
                );
                sleep(700);
                screenshot("album_scroll");
                if (!albumListObservable()) {
                    return writeFailure(
                        "ALBUM_LIST_NOT_OBSERVABLE",
                        "album popup dismissed by swipe"
                    );
                }
                observeAlbums();
                writeResult("ALBUM_DROPDOWN_READY");
                continue;
            }
            return writeFailure("UNEXPECTED_CONTROL", "album action=" + control.action);
        }

        EXPECTED_CONTROL_PHASE = "ALBUM_SELECTED";
        control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped after album selection");

        screenshot("grid");
        copyScreenshotRecord("grid", "picker");
        observeGrid();
        writeResult("GRID_OBSERVATION");

        while (true) {
            EXPECTED_CONTROL_PHASE = "GRID_OBSERVATION";
            control = waitControl();
            if (!control) return writeFailure("CONTROL_TIMEOUT", "grid control timeout");
            if (control.action === "stop") return writeFailure("STOPPED", "stopped in image grid");
            if (control.action === "select_bounds" &&
                String(control.semantic || "") === "image_select") {
                var liveTarget = findLiveThumbnail(
                    control.thumbnail_id, control.bounds
                );
                if (!mbsForegroundProof() ||
                    !activityIsAllowed(observedActivity(), MBS_PICKER_ACTIVITIES)) {
                    return writeFailure(
                        "MBS_FOREGROUND_NOT_PROVEN",
                        "picker package or activity changed before image selection"
                    );
                }
                if (!liveTarget) {
                    return writeFailure(
                        "SELECT_TARGET_CHANGED",
                        "signed thumbnail id/bounds no longer match a live node"
                    );
                }
                if (!tapBounds(liveTarget.bounds)) return writeFailure("SELECT_BOUNDS_INVALID", "invalid thumbnail bounds");
                // A dispatched tap is not an observed selected state. The
                // selected flag remains false until independent evidence
                // proves the exact composer preview.
                SELECTION.tapped = true;
                SELECTION.selected = false;
                sleep(1200);
                screenshot("image_selected");
                writeResult("IMAGE_SELECTED");
                break;
            }
            if (control.action === "swipe_grid") {
                var fromGrid = control.start || [540, 2000];
                var toGrid = control.end || [540, 1450];
                swipe(
                    Number(fromGrid[0]), Number(fromGrid[1]),
                    Number(toGrid[0]), Number(toGrid[1]), 450
                );
                sleep(700);
                screenshot("grid_scroll");
                copyScreenshotRecord("grid_scroll", "picker");
                observeGrid();
                writeResult("GRID_OBSERVATION");
                continue;
            }
            return writeFailure("UNEXPECTED_CONTROL", "grid action=" + control.action);
        }

        EXPECTED_CONTROL_PHASE = "IMAGE_SELECTED";
        control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped after image selection");
        if (control.action !== "confirm" ||
            String(control.semantic || "") !== "picker_done") {
            return writeFailure("UNEXPECTED_CONTROL", "post-selection action=" + control.action);
        }

        // MBS exposes the footer "Done" as a non-clickable ViewGroup; require
        // the exact label in the footer strip rather than a clickable flag.
        if (!activityIsAllowed(observedActivity(), MBS_PICKER_ACTIVITIES)) {
            return writeFailure(
                "MBS_PICKER_ACTIVITY_NOT_ALLOWED",
                "picker activity changed before the Done control"
            );
        }
        var confirm = findNodeExact(["done"], {minY: 2000});
        if (!confirm || !tapNode(confirm, "Done")) {
            return writeFailure("CONFIRM_CONTROL_NOT_FOUND", "no confirm control after selection");
        }
        activity = waitActivity(MBS_COMPOSER_ACTIVITIES, 15000);
        if (!activityIsAllowed(activity, MBS_COMPOSER_ACTIVITIES)) {
            return writeFailure("CONFIRM_NOT_RETURNED_TO_COMPOSER", String(activity));
        }
        SELECTION.confirmed = true;
        SELECTION.returned_to_composer = true;
        screenshot("confirmed");
        writeResult("CONFIRMED", {activity: activity});
        EXPECTED_CONTROL_PHASE = "CONFIRMED";
        control = waitControl();
        if (!control || control.action === "stop") return writeFailure("STOPPED", "stopped after confirm");

        activity = waitActivity(MBS_COMPOSER_ACTIVITIES, 15000);
        if (!activityIsAllowed(activity, MBS_COMPOSER_ACTIVITIES)) {
            return writeFailure(
                "CONFIRM_NOT_RETURNED_TO_COMPOSER", String(activity)
            );
        }
        SELECTION.returned_to_composer = true;
        screenshot("preview");
        copyScreenshotRecord("preview", "composer");
        observePreview();
        writeResult("COMPOSER_PREVIEW", {activity: activity});

        EXPECTED_CONTROL_PHASE = "COMPOSER_PREVIEW";
        control = waitControl();
        if (!control) return writeFailure("CONTROL_TIMEOUT", "preview control timeout");
        if (control.action === "stop") return writeFailure("STOPPED", "stopped at preview");
        if (control.action !== "finish") return writeFailure("UNEXPECTED_CONTROL", "preview action=" + control.action);

        var finalScreenshots = {};
        var screenshotHashes = {};
        var screenshotKeys = ["picker", "composer"];
        for (var screenshotIndex = 0;
             screenshotIndex < screenshotKeys.length;
             screenshotIndex++) {
            var screenshotKey = screenshotKeys[screenshotIndex];
            var screenshotRecord = SCREENSHOT_RECORDS[screenshotKey];
            if (!screenshotRecord || !screenshotRecord.path ||
                !screenshotRecord.sha256) {
                return writeFailure(
                    "SCREENSHOT_EVIDENCE_MISSING",
                    "final result was missing signed screenshot evidence"
                );
            }
            finalScreenshots[screenshotKey] = screenshotRecord.path;
            screenshotHashes[screenshotKey] = screenshotRecord.sha256;
        }
        writeResult("FINAL", {
            activity: activity,
            album: request.album,
            screenshots: finalScreenshots,
            screenshot_hashes: screenshotHashes,
            match: null,
            preview: LAST_PREVIEW,
            selection: SELECTION
        });

        // FINAL is only a completion signal. Keep this executor alive so MBS
        // stays foregrounded while Python independently verifies the composer
        // handoff and publishes. Python releases this gate at process exit;
        // a new run also releases it cooperatively through bridge.start().
        EXPECTED_CONTROL_PHASE = "FINAL";
        control = waitControl(1800000);
        if (!control || control.action === "stop") {
            return writeFailure("STOPPED", "stopped after handoff hold");
        }
        if (control.action !== "handoff_release") {
            return writeFailure("UNEXPECTED_CONTROL", "handoff action=" + control.action);
        }
        writeResult("HANDOFF_RELEASED", {activity: activity});
    } catch (error) {
        var errorCode = error && String(error.message || "") === "AUTOX_CONTROL_GUARD_INVALID"
            ? "AUTOX_CONTROL_GUARD_INVALID"
            : "AUTOX_SCRIPT_ERROR";
        writeFailure(errorCode, error && error.stack ? error.stack : error);
    }
}

main();
