// Read-only probe of Android Java APIs available to the installed AutoX 6.5.5
// runtime. It performs no UI action and changes no system state.
var OUT = "/sdcard/Download/socialai_autox_java_probe.json";

function safe(name, fn) {
    try {
        return {ok: true, value: fn()};
    } catch (e) {
        return {ok: false, error: String(e)};
    }
}

var report = {schema_version: 1, generated_at_ms: Date.now(), checks: {}};

report.checks.settings = safe("settings", function() {
    return {
        accelerometer: android.provider.Settings.System.getInt(
            context.getContentResolver(), "accelerometer_rotation", -1
        ),
        user: android.provider.Settings.System.getInt(
            context.getContentResolver(), "user_rotation", -1
        ),
        canWrite: android.provider.Settings.System.canWrite(context)
    };
});

report.checks.inputMethod = safe("inputMethod", function() {
    var m = context.getSystemService(context.INPUT_METHOD_SERVICE);
    return {
        available: !!m,
        acceptingText: m ? !!m.isAcceptingText() : null,
        inputViewShown: m ? !!m.isInputViewShown() : null,
        active: m ? !!m.isActive() : null
    };
});

report.checks.launchComponent = safe("launchComponent", function() {
    var intent = context.getPackageManager().getLaunchIntentForPackage(
        "org.autojs.autoxjs.v6"
    );
    if (!intent) return {launchable: false};
    var component = intent.getComponent();
    return {
        launchable: true,
        component: component ? String(component.flattenToString()) : null,
        action: intent.getAction() ? String(intent.getAction()) : null
    };
});

report.checks.mediaStore = safe("mediaStore", function() {
    var projection = [
        android.provider.MediaStore.Images.Media._ID,
        android.provider.MediaStore.Images.Media.DISPLAY_NAME,
        android.provider.MediaStore.Images.Media.DATA,
        android.provider.MediaStore.Images.Media.SIZE,
        android.provider.MediaStore.Images.Media.WIDTH,
        android.provider.MediaStore.Images.Media.HEIGHT,
        android.provider.MediaStore.Images.Media.MIME_TYPE
    ];
    var cursor = context.getContentResolver().query(
        android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
        projection, null, null, null
    );
    if (!cursor) return {available: false, count: 0, rows: []};
    var rows = [];
    var count = 0;
    try {
        count = cursor.getCount();
        var limit = Math.min(count, 3);
        for (var i = 0; i < limit; i++) {
            cursor.moveToPosition(i);
            var row = {};
            for (var p = 0; p < projection.length; p++) {
                var column = projection[p];
                var index = cursor.getColumnIndex(column);
                if (index >= 0 && !cursor.isNull(index)) {
                    row[String(column)] = String(cursor.getString(index));
                }
            }
            rows.push(row);
        }
    } finally {
        cursor.close();
    }
    return {available: true, count: count, rows: rows};
});

files.write(OUT, JSON.stringify(report));
