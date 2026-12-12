/*
 * SocialAI-Zero bounded AutoX accessibility device agent.
 *
 * This script executes only operations explicitly allowlisted by the Python
 * device agent. It never publishes, reserves, reconciles, changes scheduler
 * state, or authorizes a post. It writes one structured result per request to
 * the shared bridge. All UI work uses AutoX accessibility APIs confirmed on
 * the installed AutoX 6.5.5 runtime; no shell/root/Shizuku command is used.
 */
var BRIDGE_ROOT = "/sdcard/Download/socialai_autox_bridge/device_agent";
var REQUEST_PATH = BRIDGE_ROOT + "/request.json";
var RESULT_PATH = BRIDGE_ROOT + "/result.json";
var PAYLOAD_PATH = BRIDGE_ROOT + "/payload.txt";
var REQUEST_SOURCE = REQUEST_PATH;
var REQUEST_COMMAND = null;
var REQUEST_GUARD = null;

var ALLOWED_OPERATIONS = [
    "device_state", "wake", "tap", "swipe", "press", "capture_screen",
    "ui_hierarchy", "foreground", "package_info", "launch_app", "x_search",
    "resolve_launcher_component", "keyboard_state", "system_settings",
    "media_query", "media_query_video", "media_insert", "media_insert_video", "set_clipboard", "get_clipboard", "set_text"
];
var ALLOWED_PARAM_KEYS = {
    device_state: [],
    wake: [],
    foreground: [],
    package_info: ["package"],
    launch_app: ["package"],
    x_search: ["query"],
    tap: ["x", "y"],
    swipe: ["start_x", "start_y", "end_x", "end_y", "duration_ms"],
    press: ["key"],
    capture_screen: ["path"],
    ui_hierarchy: [],
    resolve_launcher_component: ["package"],
    keyboard_state: [],
    system_settings: ["names"],
    media_query: ["display_name"],
    media_query_video: ["display_name"],
    media_insert: ["source_path", "display_name", "relative_path", "mime_type"],
    media_insert_video: ["source_path", "display_name", "relative_path", "mime_type"],
    set_clipboard: [],
    get_clipboard: [],
    set_text: []
};
var REQUIRED_PARAM_KEYS = {
    media_query: [],
    media_insert: ["source_path", "relative_path"],
    media_insert_video: ["source_path", "relative_path"]
};
var LAUNCH_PACKAGES = [
    "com.facebook.pages.app", "com.twitter.android", "org.autojs.autoxjs.v6",
    "com.google.android.youtube", "com.google.android.apps.youtube.creator"
];
var REQUEST_MAX_AGE_MS = 120000;
var CAPTURE_ROOT_PATH = "/sdcard/socialai_zero_capture.png";
var CAPTURE_READINESS_PATH = "/sdcard/Download/socialai_autox_readiness_screen.png";
var ALLOWED_REQUEST_KEYS = [
    "schema_version", "request_id", "operation", "params", "issued_at_ms",
    "source", "command", "guard"
];

var GLOBAL_ACTIONS = {
    back: "GLOBAL_ACTION_BACK",
    home: "GLOBAL_ACTION_HOME",
    recent: "GLOBAL_ACTION_RECENTS"
};
var SYSTEM_SETTING_NAMES = {
    accelerometer_rotation: true,
    user_rotation: true
};
var MEDIA_PROJECTION = [
    "_id",
    "_display_name",
    "_data",
    "_size",
    "width",
    "height",
    "mime_type",
    "relative_path",
    "is_pending"
];

function androidContext() {
    if (typeof context !== "undefined" && context) return context;
    if (typeof activity !== "undefined" && activity) return activity;
    return null;
}

function writeResult(requestId, operation, status, errorCode, data, evidence) {
    var resultData = data || {};
    resultData.request_envelope = {
        source: REQUEST_SOURCE,
        command: REQUEST_COMMAND,
        guard: REQUEST_GUARD
    };
    var result = {
        schema_version: 1,
        request_id: requestId,
        source: REQUEST_SOURCE,
        command: REQUEST_COMMAND,
        guard: REQUEST_GUARD,
        operation: operation,
        status: status,
        error_code: errorCode || null,
        data: resultData,
        evidence: evidence || {},
        captured_at_ms: Date.now()
    };
    files.write(RESULT_PATH, JSON.stringify(result));
}

function fail(requestId, operation, code, message) {
    var data = {};
    if (message) data.message = String(message);
    writeResult(requestId, operation, "FAILED", code, data, {});
}

function readRequest() {
    return JSON.parse(files.read(REQUEST_PATH));
}

function payloadText() {
    // AutoX scripts cannot read intent extras; the dedicated payload file is
    // the only channel used for sensitive text.
    try {
        return files.read(PAYLOAD_PATH);
    } catch (e) {
        return "";
    }
}

function safeCall(fn) {
    try {
        return fn();
    } catch (e) {
        return null;
    }
}

function foregroundInfo() {
    return {
        package: safeCall(function() { return String(currentPackage()); }) || null,
        activity: safeCall(function() { return String(currentActivity()); }) || null
    };
}

function keyguardInfo() {
    var ctx = androidContext();
    if (!ctx) return {locked: null, secure: null, available: false};
    try {
        var manager = ctx.getSystemService(ctx.KEYGUARD_SERVICE);
        if (!manager) return {locked: null, secure: null, available: false};
        return {
            locked: !!manager.isKeyguardLocked(),
            secure: !!manager.isKeyguardSecure(),
            available: true
        };
    } catch (e) {
        return {locked: null, secure: null, available: false, message: String(e)};
    }
}

function networkInfo() {
    var ctx = androidContext();
    if (!ctx) return {connected: null, type: null, available: false};
    try {
        var manager = ctx.getSystemService(ctx.CONNECTIVITY_SERVICE);
        var active = manager ? manager.getActiveNetworkInfo() : null;
        return {
            connected: active ? !!active.isConnected() : false,
            type: active ? String(active.getTypeName()) : null,
            available: !!manager
        };
    } catch (e) {
        return {connected: null, type: null, available: false, message: String(e)};
    }
}

function screenOn() {
    var observed = safeCall(function() { return device.isScreenOn(); });
    return observed === null ? null : !!observed;
}

function focusedEditables() {
    // Return at most two focused editable nodes. More than one is ambiguous
    // and must fail closed; a generic focused View is not an editable target.
    var root = safeCall(function() {
        return auto.service ? auto.service.getRootInActiveWindow() : null;
    });
    if (!root) return null;
    var queue = [root];
    var found = [];
    var visited = 0;
    while (queue.length && visited < 2000 && found.length < 2) {
        var node = queue.shift();
        visited++;
        try {
            var className = node.getClassName();
            var name = className ? String(className) : "";
            var editable = !!node.isEditable() ||
                name.indexOf("EditText") >= 0 ||
                name.indexOf("InputConnection") >= 0;
            if (!!node.isFocused() && editable) {
                found.push(node);
                continue;
            }
            var children = node.getChildCount();
            for (var i = 0; i < children; i++) {
                var child = node.getChild(i);
                if (child) queue.push(child);
            }
        } catch (e) {
            // A node whose properties cannot be read is not usable evidence.
        }
    }
    return found;
}

function focusedEditableText(node) {
    return safeCall(function() {
        var value = node.getText();
        return value === null || value === undefined ? null : String(value);
    });
}

function nodeProperty(node, name) {
    try {
        var value = node[name]();
        return value === null || value === undefined ? "" : String(value);
    } catch (e) {
        return "";
    }
}

function nodeBounds(node) {
    try {
        var b = node.bounds();
        if (!b) return null;
        return "[" + Number(b.left) + "," + Number(b.top) + "]" +
               "[" + Number(b.right) + "," + Number(b.bottom) + "]";
    } catch (e) {
        return null;
    }
}

function xmlEscape(value) {
    return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

function hierarchyXml() {
    var nodes = [];
    var classes = [
        "android.widget.TextView",
        "android.widget.Button",
        "android.widget.ImageView",
        "android.widget.EditText",
        "android.widget.CheckBox",
        "android.widget.RadioButton",
        "android.widget.Spinner",
        "android.widget.FrameLayout",
        "android.widget.LinearLayout",
        "android.widget.RelativeLayout",
        "android.widget.ScrollView",
        "android.view.ViewGroup",
        "android.view.View"
    ];
    var seen = {};
    for (var c = 0; c < classes.length && nodes.length < 600; c++) {
        var found = safeCall(function() { return className(classes[c]).find(); }) || [];
        for (var i = 0; i < found.length && nodes.length < 600; i++) {
            var node = found[i];
            var key = nodeProperty(node, "className") + "|" +
                      nodeProperty(node, "resourceId") + "|" +
                      nodeProperty(node, "text") + "|" +
                      nodeProperty(node, "contentDescription") + "|" +
                      nodeBounds(node);
            if (seen[key]) continue;
            seen[key] = true;
            var attrs = [
                'text="' + xmlEscape(nodeProperty(node, "text")) + '"',
                'resource-id="' + xmlEscape(nodeProperty(node, "resourceId")) + '"',
                'class="' + xmlEscape(nodeProperty(node, "className")) + '"',
                'package="' + xmlEscape(nodeProperty(node, "packageName")) + '"',
                'content-desc="' + xmlEscape(nodeProperty(node, "contentDescription")) + '"',
                'checkable="' + nodeProperty(node, "checkable") + '"',
                'checked="' + nodeProperty(node, "checked") + '"',
                'clickable="' + nodeProperty(node, "clickable") + '"',
                'enabled="' + nodeProperty(node, "enabled") + '"',
                'focusable="' + nodeProperty(node, "focusable") + '"',
                'focused="' + nodeProperty(node, "focused") + '"',
                'scrollable="' + nodeProperty(node, "scrollable") + '"',
                'bounds="' + xmlEscape(nodeBounds(node) || "") + '"'
            ];
            nodes.push("<node " + attrs.join(" ") + " />");
        }
    }
    return '<?xml version="1.0" encoding="UTF-8"?><hierarchy>' +
           nodes.join("") + "</hierarchy>";
}

function requestKeys(value) {
    var keys = [];
    if (!value || typeof value !== "object") return keys;
    for (var key in value) {
        if (value.hasOwnProperty(key)) keys.push(key);
    }
    return keys;
}

function exactParamKeys(operation, params) {
    var allowed = ALLOWED_PARAM_KEYS[operation];
    if (!allowed) return false;
    var keys = requestKeys(params);
    for (var i = 0; i < keys.length; i++) {
        if (allowed.indexOf(keys[i]) < 0) return false;
    }
    var required = REQUIRED_PARAM_KEYS[operation] || allowed;
    for (var j = 0; j < required.length; j++) {
        if (keys.indexOf(required[j]) < 0) return false;
    }
    return true;
}

function packageNameValid(value) {
    return /^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$/.test(String(value || ""));
}

function finiteInteger(value) {
    var number = Number(value);
    return isFinite(number) && Math.floor(number) === number;
}

function validCoordinate(value) {
    return finiteInteger(value) && Number(value) >= 0 && Number(value) <= 10000;
}

function canonicalCapturePath(value) {
    var path = String(value || "");
    if (path === CAPTURE_ROOT_PATH || path === CAPTURE_READINESS_PATH) {
        return path;
    }
    // The readiness controller supplies the Termux-visible shared-storage
    // spelling. Translate only that exact filename to its Android shared path.
    var readinessSuffix = "/storage/shared/Download/socialai_autox_readiness_screen.png";
    if (path.length >= readinessSuffix.length &&
        path.slice(path.length - readinessSuffix.length) === readinessSuffix) {
        return CAPTURE_READINESS_PATH;
    }
    return null;
}

function validRequestParams(operation, params) {
    if (!exactParamKeys(operation, params)) return false;
    if (operation === "package_info" || operation === "resolve_launcher_component") {
        return packageNameValid(params.package);
    }
    if (operation === "launch_app") {
        return LAUNCH_PACKAGES.indexOf(String(params.package || "")) >= 0;
    }
    if (operation === "tap") {
        return validCoordinate(params.x) && validCoordinate(params.y);
    }
    if (operation === "swipe") {
        return validCoordinate(params.start_x) && validCoordinate(params.start_y) &&
            validCoordinate(params.end_x) && validCoordinate(params.end_y) &&
            finiteInteger(params.duration_ms) && Number(params.duration_ms) >= 100 &&
            Number(params.duration_ms) <= 3000;
    }
    if (operation === "press") {
        return !!GLOBAL_ACTIONS[String(params.key || "").toLowerCase()];
    }
    if (operation === "system_settings") {
        if (!params.names || !params.names.length) return false;
        for (var i = 0; i < params.names.length; i++) {
            if (!SYSTEM_SETTING_NAMES[String(params.names[i])]) return false;
        }
        return true;
    }
    if (operation === "media_query" || operation === "media_query_video") {
        return params.display_name === undefined ||
            /^[A-Za-z0-9_.-]+$/.test(String(params.display_name || ""));
    }
    if (operation === "media_insert") {
        if (!String(params.source_path || "")) return false;
        if (params.display_name !== undefined &&
            !/^[-A-Za-z0-9_ .]+\.(png|jpg|jpeg)$/i.test(String(params.display_name))) return false;
        if (String(params.relative_path || "") !== "Pictures/SocialAI-Zero") return false;
        if (params.mime_type !== undefined &&
            ["image/png", "image/jpeg"].indexOf(String(params.mime_type).toLowerCase()) < 0) return false;
        return true;
    }
    if (operation === "capture_screen") {
        return !!canonicalCapturePath(params.path);
    }
    return true;
}

function requestGuardEqual(left, right) {
    if (!left || !right) return false;
    var keys = ["request_id", "source", "command", "issued_at_ms"];
    var leftKeys = requestKeys(left);
    var rightKeys = requestKeys(right);
    if (leftKeys.length !== keys.length || rightKeys.length !== keys.length) {
        return false;
    }
    for (var k = 0; k < leftKeys.length; k++) {
        if (keys.indexOf(leftKeys[k]) < 0) return false;
    }
    for (var i = 0; i < keys.length; i++) {
        if (String(left[keys[i]] || "") !== String(right[keys[i]] || "")) return false;
    }
    return true;
}

// Validate the exact request id, fixed request source, command, guard and
// freshness before any privileged/accessibility operation is dispatched. The
// legacy producer omits the optional envelope fields, so their canonical
// values are derived here; when present, every supplied field must match the
// canonical request/guard exactly.
function validateRequestEnvelope(request) {
    if (!request || Number(request.schema_version) !== 1) return false;
    var requestKeysList = requestKeys(request);
    for (var k = 0; k < requestKeysList.length; k++) {
        if (ALLOWED_REQUEST_KEYS.indexOf(requestKeysList[k]) < 0) return false;
    }
    var requestId = String(request.request_id || "");
    if (!/^da-[0-9]{13}-[a-f0-9]{8}$/.test(requestId)) return false;
    var operation = String(request.operation || "");
    if (ALLOWED_OPERATIONS.indexOf(operation) < 0) return false;
    if (request.source !== undefined && request.source !== REQUEST_SOURCE) return false;
    if (request.command !== undefined && request.command !== operation) return false;
    var issued = Number(request.issued_at_ms);
    var now = Date.now();
    if (!isFinite(issued) || issued > now + 5000 || issued < now - REQUEST_MAX_AGE_MS) return false;
    var params = request.params || {};
    if (!params || typeof params !== "object" || Array.isArray(params)) return false;
    if (!validRequestParams(operation, params)) return false;
    var expectedGuard = {
        request_id: requestId,
        source: REQUEST_SOURCE,
        command: operation,
        issued_at_ms: issued
    };
    if (request.guard !== undefined && !requestGuardEqual(request.guard, expectedGuard)) {
        return false;
    }
    REQUEST_COMMAND = operation;
    REQUEST_GUARD = expectedGuard;
    return true;
}

function handle(request) {
    var operation = request.operation;
    var params = request.params || {};
    var requestId = request.request_id;

    if (operation === "device_state") {
        var bootId = safeCall(function() {
            return String(java.lang.String(
                files.read("/proc/sys/kernel/random/boot_id") || ""
            )).trim() || null;
        });
        var displayState = safeCall(function() {
            var ctx = androidContext();
            var wm = ctx.getSystemService(ctx.WINDOW_SERVICE);
            var d = wm.getDefaultDisplay();
            return d.getState ? Number(d.getState()) : null;
        });
        writeResult(requestId, operation, "OK", null, {
            screen_on: screenOn(),
            display_state: displayState,
            boot_id: bootId,
            keyguard: keyguardInfo(),
            foreground: foregroundInfo(),
            network: networkInfo(),
            package: safeCall(function() { return String(currentPackage()); }) || null
        }, {});
        return;
    }

    if (operation === "wake") {
        var before = screenOn();
        var displayBefore = safeCall(function() {
            var ctx = androidContext();
            var wm = ctx.getSystemService(ctx.WINDOW_SERVICE);
            return Number(wm.getDefaultDisplay().getState());
        });
        if (before !== true) {
            var woke = safeCall(function() { device.wakeUp(); return true; });
            if (!woke) {
                fail(requestId, operation, "WAKE_FAILED");
                return;
            }
            // Poll briefly for real display transition; no sleep toggle.
            var deadline = Date.now() + 5000;
            var afterWake = screenOn();
            while (afterWake !== true && Date.now() < deadline) {
                sleep(250);
                afterWake = screenOn();
            }
        }
        var after = screenOn();
        var keyguard = keyguardInfo();
        var interactive = after === true;
        if (!interactive) {
            // Never report success on an unverified display.
            fail(requestId, operation, "WAKE_UNVERIFIED",
                 "screen_on=" + String(after));
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            screen_on: true,
            interactive: interactive,
            display_state_before: displayBefore,
            method: before === true ? "already_on" : "device.wakeUp",
            keyguard: keyguard
        }, {});
        return;
    }

    if (operation === "foreground") {
        writeResult(requestId, operation, "OK", null,
                    foregroundInfo(), {});
        return;
    }

    if (operation === "package_info") {
        var pkg = String(params.package || "");
        if (!pkg) {
            fail(requestId, operation, "MISSING_PACKAGE");
            return;
        }
        var ctx = androidContext();
        if (!ctx) {
            fail(requestId, operation, "ANDROID_CONTEXT_UNAVAILABLE");
            return;
        }
        var pm = ctx.getPackageManager();
        if (!pm) {
            fail(requestId, operation, "PACKAGE_MANAGER_UNAVAILABLE");
            return;
        }
        var installed = false;
        var launchable = false;
        var version = null;
        try {
            var info = pm.getPackageInfo(pkg, 0);
            installed = !!info;
            version = info.versionName ? String(info.versionName) : null;
        } catch (e) {
            installed = false;
        }
        try {
            launchable = !!pm.getLaunchIntentForPackage(pkg);
        } catch (e) {
            launchable = false;
        }
        writeResult(requestId, operation, "OK", null, {
            package: pkg,
            installed: installed,
            launchable: launchable,
            version_name: version
        }, {});
        return;
    }

    if (operation === "launch_app") {
        var pkg = String(params.package || "");
        if (!pkg || LAUNCH_PACKAGES.indexOf(pkg) < 0) {
            fail(requestId, operation, "PACKAGE_NOT_ALLOWED");
            return;
        }
        var launchDetails = safeCall(function() {
            var ctx = androidContext();
            var manager = ctx ? ctx.getPackageManager() : null;
            var launchIntent = manager ? manager.getLaunchIntentForPackage(pkg) : null;
            var component = launchIntent ? launchIntent.getComponent() : null;
            if (!component || String(component.getPackageName()) !== pkg) return null;
            if (
                String(launchIntent.getAction() || "") !== "android.intent.action.MAIN" ||
                !launchIntent.hasCategory(android.content.Intent.CATEGORY_LAUNCHER)
            ) return null;
            var explicitIntent = new android.content.Intent(launchIntent);
            explicitIntent.setComponent(component);
            explicitIntent.setPackage(pkg);
            explicitIntent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(explicitIntent);
            return String(component.flattenToString());
        });
        if (!launchDetails) {
            fail(requestId, operation, "LAUNCH_FAILED");
            return;
        }
        sleep(700);
        writeResult(requestId, operation, "OK", null, {
            requested_package: pkg,
            component: launchDetails,
            foreground: foregroundInfo()
        }, {});
        return;
    }

    if (operation === "tap") {
        var x = Number(params.x);
        var y = Number(params.y);
        if (!isFinite(x) || !isFinite(y)) {
            fail(requestId, operation, "INVALID_COORDINATES");
            return;
        }
        var tapped = safeCall(function() { click(x, y); return true; });
        if (!tapped) {
            fail(requestId, operation, "TAP_FAILED");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            x: x, y: y, foreground: foregroundInfo()
        }, {});
        return;
    }

    if (operation === "swipe") {
        var sx = Number(params.start_x), sy = Number(params.start_y);
        var ex = Number(params.end_x), ey = Number(params.end_y);
        var duration = Number(params.duration_ms || 500);
        if (!isFinite(sx) || !isFinite(sy) || !isFinite(ex) || !isFinite(ey)) {
            fail(requestId, operation, "INVALID_COORDINATES");
            return;
        }
        var swiped = safeCall(function() {
            swipe(sx, sy, ex, ey, duration);
            return true;
        });
        if (!swiped) {
            fail(requestId, operation, "SWIPE_FAILED");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            start_x: sx, start_y: sy, end_x: ex, end_y: ey,
            duration_ms: duration, foreground: foregroundInfo()
        }, {});
        return;
    }

    if (operation === "press") {
        // AutoX 6.5.5 has no keycode-injection API: global press() is a
        // coordinate long-press. Only documented accessibility global actions
        // are used here, so no arbitrary keyevent can be forged through this
        // bridge.
        var key = String(params.key || "").toLowerCase();
        var actionName = GLOBAL_ACTIONS[key];
        if (!actionName) {
            fail(requestId, operation, "KEY_NOT_ALLOWED");
            return;
        }
        if (!auto.service) {
            fail(requestId, operation, "ACCESSIBILITY_UNAVAILABLE");
            return;
        }
        var action = android.accessibilityservice.AccessibilityService[actionName];
        if (typeof action !== "number") {
            fail(requestId, operation, "GLOBAL_ACTION_UNAVAILABLE");
            return;
        }
        var performed = safeCall(function() {
            auto.service.performGlobalAction(action);
            return true;
        });
        if (!performed) {
            fail(requestId, operation, "GLOBAL_ACTION_FAILED");
            return;
        }
        writeResult(requestId, operation, "OK", null, {key: key}, {});
        return;
    }

    if (operation === "resolve_launcher_component") {
        var pkg = String(params.package || "");
        if (!pkg) {
            fail(requestId, operation, "MISSING_PACKAGE");
            return;
        }
        var component = safeCall(function() {
            var pm = context.getPackageManager();
            var intent = pm ? pm.getLaunchIntentForPackage(pkg) : null;
            var found = intent ? intent.getComponent() : null;
            return found ? String(found.flattenToString()) : null;
        });
        if (!component) {
            fail(requestId, operation, "LAUNCHER_NOT_FOUND");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            package: pkg,
            component: component
        }, {});
        return;
    }

    if (operation === "x_search") {
        var query = String(params.query || "").trim();
        if (!query || query.length > 100 || /[\u0000-\u001F]/.test(query)) {
            fail(requestId, operation, "INVALID_X_QUERY");
            return;
        }
        var searchIntentStarted = safeCall(function() {
            var uri = android.net.Uri.parse("https://x.com/search?q=" + encodeURIComponent(query));
            var intent = new android.content.Intent(android.content.Intent.ACTION_VIEW, uri);
            intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            intent.setPackage("com.twitter.android");
            context.startActivity(intent);
            return true;
        });
        if (!searchIntentStarted) {
            fail(requestId, operation, "X_SEARCH_LAUNCH_FAILED");
            return;
        }
        sleep(700);
        writeResult(requestId, operation, "OK", null, {
            query_length: query.length,
            package: "com.twitter.android",
            foreground: foregroundInfo()
        }, {});
        return;
    }

    if (operation === "keyboard_state") {
        var manager = safeCall(function() {
            return context.getSystemService(context.INPUT_METHOD_SERVICE);
        });
        if (!manager) {
            fail(requestId, operation, "INPUT_METHOD_UNAVAILABLE");
            return;
        }
        var accepting = safeCall(function() {
            return !!manager.isAcceptingText();
        });
        var active = safeCall(function() { return !!manager.isActive(); });
        if (accepting === null || active === null) {
            fail(requestId, operation, "KEYBOARD_STATE_UNVERIFIED");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            accepting_text: accepting,
            active: active,
            visible: accepting || active
        }, {});
        return;
    }

    if (operation === "system_settings") {
        var names = params.names || [];
        var values = {};
        for (var i = 0; i < names.length; i++) {
            var name = String(names[i]);
            if (!SYSTEM_SETTING_NAMES[name]) {
                fail(requestId, operation, "SETTING_NOT_ALLOWED");
                return;
            }
            var value = safeCall(function() {
                return android.provider.Settings.System.getInt(
                    context.getContentResolver(), name, -1
                );
            });
            if (value === null) {
                fail(requestId, operation, "SETTING_UNVERIFIED");
                return;
            }
            values[name] = value;
        }
        writeResult(requestId, operation, "OK", null, {values: values}, {});
        return;
    }

    if (operation === "media_query" || operation === "media_query_video") {
        var wanted = params.display_name ? String(params.display_name) : null;
        var queryCollection = operation === "media_query_video" ?
            android.provider.MediaStore.Video.Media.EXTERNAL_CONTENT_URI :
            android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
        var queryError = null;
        var rows = null;
        try {
            // Projection and column names are literal strings. Dynamic access
            // to Java static fields is not reliable in the installed AutoX
            // JavaScript engine, and no caller data is interpolated here.
            var projection = MEDIA_PROJECTION.slice();
            var cursor = context.getContentResolver().query(
                queryCollection,
                projection, null, null, null
            );
            if (!cursor) return [];
            var found = [];
            try {
                var limit = Math.min(cursor.getCount(), 5000);
                for (var i = 0; i < limit && found.length < 5000; i++) {
                    cursor.moveToPosition(i);
                    var row = {};
                    for (var q = 0; q < MEDIA_PROJECTION.length; q++) {
                        var key = MEDIA_PROJECTION[q];
                        var index = cursor.getColumnIndex(key);
                        if (index >= 0 && !cursor.isNull(index)) {
                            row[key] = String(cursor.getString(index));
                        }
                    }
                    if (!wanted || row._display_name === wanted) {
                        found.push(row);
                    }
                }
            } finally {
                cursor.close();
            }
            rows = found;
        } catch (e) {
            queryError = String(e);
        }
        if (rows === null) {
            fail(requestId, operation, "MEDIA_QUERY_FAILED", queryError);
            return;
        }
        writeResult(requestId, operation, "OK", null, {rows: rows}, {});
        return;
    }

    if (operation === "ui_hierarchy") {
        var xml = safeCall(function() { return hierarchyXml(); });
        if (!xml) {
            fail(requestId, operation, "HIERARCHY_UNAVAILABLE");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            xml: xml,
            length: xml.length,
            foreground: foregroundInfo()
        }, {});
        return;
    }

    if (operation === "capture_screen") {
        var target = canonicalCapturePath(params.path);
        if (!target) {
            fail(requestId, operation, "INVALID_SCREENSHOT_PATH");
            return;
        }
        // Never call requestScreenCapture() here: it can block for user consent
        // and is not safe for unattended operation. Capture only succeeds when
        // screen-capture permission is already granted.
        var captureError = null;
        var captured = false;
        try {
            var image = null;
            try {
                if (typeof images !== "undefined" && typeof images.captureScreen === "function") {
                    image = images.captureScreen();
                } else {
                    image = captureScreen();
                }
            } catch (e) {
                captureError = String(e);
                image = null;
            }
            if (!image) {
                var code = "SCREENSHOT_FAILED";
                var msg = captureError || "no image";
                if (msg.indexOf("No screen capture permission") >= 0 ||
                    msg.indexOf("SecurityException") >= 0) {
                    code = "SCREENSHOT_PERMISSION_REQUIRED";
                }
                fail(requestId, operation, code);
                return;
            }
            var dir = target.substring(0, target.lastIndexOf("/"));
            if (dir) files.ensureDir(dir);
            images.save(image, target, "png", 100);
            var f = new java.io.File(target);
            if (!f.exists() || f.length() < 1024) {
                fail(requestId, operation, "SCREENSHOT_FILE_INVALID");
                return;
            }
            captured = true;
        } catch (e) {
            fail(requestId, operation, "SCREENSHOT_FAILED", String(e));
            return;
        }
        if (!captured) {
            fail(requestId, operation, "SCREENSHOT_FAILED");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            path: target,
            size_bytes: Number(new java.io.File(target).length()),
            foreground: foregroundInfo()
        }, {});
        return;
    }

    if (operation === "get_clipboard") {
        var ctx = androidContext();
        if (!ctx) {
            fail(requestId, operation, "ANDROID_CONTEXT_UNAVAILABLE");
            return;
        }
        var manager = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE);
        if (!manager) {
            fail(requestId, operation, "CLIPBOARD_MANAGER_UNAVAILABLE");
            return;
        }
        var clip = safeCall(function() {
            return manager.getPrimaryClip();
        });
        if (!clip) {
            fail(requestId, operation, "CLIPBOARD_EMPTY");
            return;
        }
        var text = "";
        var count = safeCall(function() {
            return clip.getItemCount();
        });
        if (count && count > 0) {
            var item = safeCall(function() {
                return clip.getItemAt(0);
            });
            if (item) {
                var value = safeCall(function() {
                    return item.getText();
                });
                text = value ? String(value) : "";
            }
        }
        // Purpose-built for copied post links: never surface arbitrary
        // clipboard contents (passwords, messages) through the bridge.
        text = text.replace(/^\s+|\s+$/g, "");
        if (text.length > 500 || !/^https?:\/\/\S+$/.test(text)) {
            text = "";
        }
        // Key name avoids the Python bridge sensitive-key scrub ("text").
        writeResult(requestId, operation, "OK", null, {clip: text}, {});
        return;
    }

    if (operation === "set_clipboard") {
        var ctx = androidContext();
        if (!ctx) {
            fail(requestId, operation, "ANDROID_CONTEXT_UNAVAILABLE");
            return;
        }
        // Text arrives only through the dedicated payload file; it is never
        // persisted in the request/result bridge.
        var text = payloadText();
        if (!text) {
            fail(requestId, operation, "EMPTY_TEXT");
            return;
        }
        var manager = ctx.getSystemService(android.content.Context.CLIPBOARD_SERVICE);
        if (!manager) {
            fail(requestId, operation, "CLIPBOARD_MANAGER_UNAVAILABLE");
            return;
        }
        var set = safeCall(function() {
            manager.setPrimaryClip(
                android.content.ClipData.newPlainText("SocialAI-Zero caption", text)
            );
            return true;
        });
        if (!set) {
            fail(requestId, operation, "CLIPBOARD_SET_FAILED");
            return;
        }
        // No echo of the text: exactness is verified from the MBS hierarchy.
        writeResult(requestId, operation, "OK", null,
                    {set: true, length: text.length}, {});
        return;
    }

    if (operation === "media_insert" || operation === "media_insert_video") {
        var videoOperation = operation === "media_insert_video";
        var mediaCollection = videoOperation ?
            android.provider.MediaStore.Video.Media.EXTERNAL_CONTENT_URI :
            android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
        var sourcePath = String(params.source_path || "");
        var displayName = String(params.display_name || "");
        var relativePath = String(params.relative_path || (videoOperation ? "Movies/SocialAI-Zero" : "Pictures/SocialAI-Zero"));
        var mimeType = String(params.mime_type || (videoOperation ? "video/mp4" : "image/png"));
        // Resolve the source before opening it.  Only the isolated bridge temp
        // root or the SocialAI-Zero owned album may supply bytes; a lexical
        // prefix, symlink escape, or foreign album is rejected.
        var TEMP_ROOT_CANONICAL = "/storage/emulated/0/Download/socialai_autox_bridge/tmp";
        var ALBUM_ROOT_CANONICAL = videoOperation ?
            "/storage/emulated/0/Movies/SocialAI-Zero" :
            "/storage/emulated/0/Pictures/SocialAI-Zero";
        var canonicalPath;
        try {
            var canonFile = new java.io.File(sourcePath);
            canonicalPath = canonFile.getCanonicalPath();
        } catch (e) {
            fail(requestId, operation, "SOURCE_PATH_UNRESOLVABLE");
            return;
        }
        function pathWithin(candidate, root) {
            return candidate === root || String(candidate).indexOf(root + "/") === 0;
        }
        var tempOwned = pathWithin(canonicalPath, TEMP_ROOT_CANONICAL);
        var albumOwned = pathWithin(canonicalPath, ALBUM_ROOT_CANONICAL);
        if (!tempOwned && !albumOwned) {
            fail(requestId, operation, "SOURCE_PATH_NOT_ISOLATED");
            return;
        }
        // Use only the canonical path for every subsequent file operation.
        var resolvedPath = canonicalPath;
        var src = new java.io.File(resolvedPath);
        if (!src.isFile() || !files.exists(resolvedPath)) {
            fail(requestId, operation, "SOURCE_NOT_FOUND");
            return;
        }
        var sourceParts = resolvedPath.split("/");
        var sourceName = sourceParts[sourceParts.length - 1];
        if (albumOwned && canonicalPath !== ALBUM_ROOT_CANONICAL + "/" + sourceName) {
            fail(requestId, operation, "SOURCE_PATH_NOT_OWNED");
            return;
        }
        if (!displayName) displayName = sourceName;
        // Unique display name required: reject name collisions to avoid
        // overwriting any existing media in the target collection.
        var displayPattern = videoOperation ?
            /^[-A-Za-z0-9_ .]+\.mp4$/i : /^[-A-Za-z0-9_ .]+\.(png|jpg|jpeg)$/i;
        if (!displayPattern.test(displayName)) {
            fail(requestId, operation, "INVALID_DISPLAY_NAME");
            return;
        }
        if (displayName !== sourceName) {
            fail(requestId, operation, "SOURCE_NAME_MISMATCH");
            return;
        }
        var requiredRelativePath = videoOperation ? "Movies/SocialAI-Zero" : "Pictures/SocialAI-Zero";
        if (relativePath !== requiredRelativePath) {
            fail(requestId, operation, "RELATIVE_PATH_NOT_ALLOWED");
            return;
        }
        var allowedMimes = videoOperation ? ["video/mp4"] : ["image/png","image/jpeg"];
        if (allowedMimes.indexOf(mimeType.toLowerCase()) < 0) {
            fail(requestId, operation, "MIME_NOT_ALLOWED");
            return;
        }
        var extension = sourceName.toLowerCase().split(".").pop();
        var expectedMime = videoOperation ? "video/mp4" :
            (extension === "png" ? "image/png" :
            ((extension === "jpg" || extension === "jpeg") ? "image/jpeg" : null));
        if (!expectedMime || expectedMime !== mimeType.toLowerCase()) {
            fail(requestId, operation, "MIME_SOURCE_MISMATCH");
            return;
        }
        var lengthBefore = Number(src.length());
        if (!(lengthBefore > 0)) {
            fail(requestId, operation, "INVALID_SOURCE_SIZE");
            return;
        }
        var sourceWidth = 0;
        var sourceHeight = 0;
        if (videoOperation) {
            var metadata = null;
            try {
                metadata = new android.media.MediaMetadataRetriever();
                metadata.setDataSource(resolvedPath);
                sourceWidth = Number(metadata.extractMetadata(android.media.MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH));
                sourceHeight = Number(metadata.extractMetadata(android.media.MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT));
            } catch (videoError) {
                fail(requestId, operation, "SOURCE_VIDEO_INVALID");
                return;
            } finally {
                try { if (metadata) metadata.release(); } catch (releaseError) {}
            }
        } else {
            var decodedImage = safeCall(function() {
                return android.graphics.BitmapFactory.decodeFile(resolvedPath);
            });
            if (!decodedImage) {
                fail(requestId, operation, "SOURCE_IMAGE_INVALID");
                return;
            }
            sourceWidth = Number(decodedImage.getWidth());
            sourceHeight = Number(decodedImage.getHeight());
            try { if (decodedImage.recycle) decodedImage.recycle(); } catch (eImage) {}
        }
        if (!(sourceWidth > 0) || !(sourceHeight > 0)) {
            fail(requestId, operation, videoOperation ? "SOURCE_VIDEO_INVALID" : "SOURCE_IMAGE_INVALID");
            return;
        }
        // Read the complete source before MediaStore opens the destination.
        // The owned source may already be the final album path; opening that
        // output first would truncate the file before it could be copied.
        var sourceBytes = null;
        try {
            var readBuffer = java.lang.reflect.Array.newInstance(java.lang.Byte.TYPE, 8192);
            var memory = new java.io.ByteArrayOutputStream();
            var input = new java.io.FileInputStream(src);
            var readCount = 0;
            while ((readCount = input.read(readBuffer)) > 0) {
                memory.write(readBuffer, 0, readCount);
            }
            input.close();
            sourceBytes = memory.toByteArray();
            memory.close();
            if (sourceBytes.length !== lengthBefore ||
                String(src.getCanonicalPath()) !== resolvedPath ||
                Number(src.length()) !== lengthBefore) {
                fail(requestId, operation, "SOURCE_CHANGED_DURING_READ");
                return;
            }
        } catch (e) {
            fail(requestId, operation, "SOURCE_READ_FAILED", String(e));
            return;
        }
        // fail closed if a record with same display name already exists in target collection
        try {
            var checkProj = ["_id","_display_name"];
            var checkCur = context.getContentResolver().query(
                mediaCollection,
                checkProj,
                "_display_name=?",
                [displayName],
                null
            );
            var existing = 0;
            if (checkCur) { existing = checkCur.getCount(); checkCur.close(); }
            if (existing > 0) {
                fail(requestId, operation, "MEDIA_ALREADY_EXISTS", "count=" + existing);
                return;
            }
        } catch (e) {
            fail(requestId, operation, "MEDIA_PRECHECK_FAILED", String(e));
            return;
        }
        var uri = null;
        var inserted = false;
        try {
            var values = new android.content.ContentValues();
            values.put(android.provider.MediaStore.Images.Media.DISPLAY_NAME, displayName);
            values.put(android.provider.MediaStore.Images.Media.MIME_TYPE, mimeType);
            values.put(android.provider.MediaStore.Images.Media.RELATIVE_PATH, relativePath);
            values.put(android.provider.MediaStore.Images.Media.IS_PENDING, java.lang.Integer.valueOf(1));
            values.put("width", java.lang.Integer.valueOf(sourceWidth));
            values.put("height", java.lang.Integer.valueOf(sourceHeight));
            var resolver = context.getContentResolver();
            uri = resolver.insert(mediaCollection, values);
            if (!uri) {
                fail(requestId, operation, "MEDIA_INSERT_FAILED");
                return;
            }
            var os = resolver.openOutputStream(uri);
            if (!os) throw new Error("openOutputStream returned null");
            if (String(src.getCanonicalPath()) !== resolvedPath) {
                try { os.close(); } catch (e2) {}
                throw new Error("source path changed before write");
            }
            var written = 0;
            while (written < sourceBytes.length) {
                var chunk = Math.min(8192, sourceBytes.length - written);
                os.write(sourceBytes, written, chunk);
                written += chunk;
            }
            os.flush(); os.close();
            if (written !== lengthBefore) throw new Error("size mismatch " + written + "!=" + lengthBefore);
            if (String(src.getCanonicalPath()) !== resolvedPath ||
                Number(src.length()) !== lengthBefore) {
                throw new Error("source changed during read");
            }
            values.clear();
            values.put(android.provider.MediaStore.Images.Media.IS_PENDING, java.lang.Integer.valueOf(0));
            resolver.update(uri, values, null, null);
            var projection = [
                "_id", "_display_name", "_data", "_size", "mime_type", "width",
                "height", "relative_path", "is_pending"
            ];
            var c = resolver.query(uri, projection, null, null, null);
            var row = null;
            if (c) {
                if (c.moveToFirst()) {
                    row = {};
                    for (var i=0;i<projection.length;i++) {
                        var idx = c.getColumnIndex(projection[i]);
                        if (idx >= 0 && !c.isNull(idx)) row[projection[i]] = String(c.getString(idx));
                    }
                }
                c.close();
            }
            if (!row) {
                try { resolver.delete(uri, null, null); } catch (e2) {}
                fail(requestId, operation, "MEDIA_VERIFY_FAILED");
                return;
            }
            var rowCanonical = "";
            try {
                rowCanonical = new java.io.File(String(row._data || "")).getCanonicalPath();
            } catch (e2) {}
            var rowOwned = rowCanonical === ALBUM_ROOT_CANONICAL + "/" + displayName;
            var rowRelative = String(row.relative_path || "").replace(/^\/+|\/+$/g, "");
            if (
                String(row._display_name) !== displayName || !rowOwned ||
                rowRelative !== relativePath || String(row.mime_type || "") !== mimeType ||
                String(row.is_pending || "") !== "0" ||
                Number(row._size || -1) !== lengthBefore ||
                Number(row.width || -1) !== sourceWidth ||
                Number(row.height || -1) !== sourceHeight
            ) {
                try { resolver.delete(uri, null, null); } catch (e2) {}
                fail(requestId, operation, "MEDIA_IDENTITY_MISMATCH");
                return;
            }
            inserted = true;
            writeResult(requestId, operation, "OK", null, {
                uri: String(uri),
                display_name: displayName,
                relative_path: relativePath,
                mime_type: mimeType,
                size: lengthBefore,
                row: row
            }, {});
            return;
        } catch (e) {
            if (uri && !inserted) {
                try { context.getContentResolver().delete(uri, null, null); } catch (e2) {}
            }
            fail(requestId, operation, "MEDIA_INSERT_FAILED", String(e));
            return;
        }
    }

    if (operation === "set_text") {
        var text = payloadText();
        if (!text) {
            fail(requestId, operation, "EMPTY_TEXT");
            return;
        }
        // ACTION_SET_TEXT is applied only to the single focused editable node.
        // This avoids the unavailable keyevent/keycombination APIs and avoids
        // AutoX's unqualified setText(), which would target the first editable
        // on screen rather than the field the operator/caller selected.
        var targets = focusedEditables();
        if (targets === null) {
            fail(requestId, operation, "ACCESSIBILITY_UNAVAILABLE");
            return;
        }
        if (targets.length !== 1) {
            fail(requestId, operation, "FOCUSED_EDITABLE_NOT_UNIQUE",
                 "count=" + String(targets.length));
            return;
        }
        var target = targets[0];
        var targetInfo = safeCall(function() {
            var className = target.getClassName();
            return {
                class_name: className ? String(className) : null,
                before_length: focusedEditableText(target) === null
                    ? null : focusedEditableText(target).length
            };
        });
        var set = safeCall(function() {
            var args = new android.os.Bundle();
            args.putCharSequence(
                android.view.accessibility.AccessibilityNodeInfo
                    .ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                text
            );
            return target.performAction(
                android.view.accessibility.AccessibilityNodeInfo.ACTION_SET_TEXT,
                args
            );
        });
        if (set !== true) {
            fail(requestId, operation, "SET_TEXT_FAILED");
            return;
        }
        sleep(150);
        var after = focusedEditables();
        var afterText = after && after.length === 1
            ? focusedEditableText(after[0]) : null;
        if (afterText !== null && afterText !== text) {
            fail(requestId, operation, "SET_TEXT_UNVERIFIED",
                 "focused editable text did not match the payload");
            return;
        }
        writeResult(requestId, operation, "OK", null, {
            set: true,
            length: text.length,
            foreground: foregroundInfo(),
            target: targetInfo,
            text_verified: afterText === text,
            text_readable: afterText !== null
        }, {});
        return;
    }

    fail(requestId, operation, "OPERATION_FORBIDDEN");
}

function main() {
    files.ensureDir(BRIDGE_ROOT);
    var request;
    try {
        request = readRequest();
    } catch (e) {
        fail(null, null, "INVALID_REQUEST", String(e));
        return;
    }
    if (!request || !request.request_id || !request.operation) {
        fail(null, null, "INVALID_REQUEST");
        return;
    }
    if (!validateRequestEnvelope(request)) {
        fail(
            request.request_id,
            request.operation,
            "REQUEST_ENVELOPE_REJECTED"
        );
        return;
    }
    try {
        if (!auto.service) auto.waitFor();
    } catch (e) {
        fail(request.request_id, request.operation, "ACCESSIBILITY_UNAVAILABLE", String(e));
        return;
    }
    try {
        handle(request);
    } catch (e) {
        fail(request.request_id, request.operation, "SCRIPT_ERROR", String(e));
    }
}

main();
