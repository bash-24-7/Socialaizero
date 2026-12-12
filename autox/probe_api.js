auto.waitFor();
var names = [
  "auto", "app", "console", "device", "text", "desc", "id", "className",
  "bounds", "clickable", "scrollable", "enabled", "selected", "checkable",
  "swipe", "tap", "press", "longClick", "captureScreen", "images",
  "currentActivity", "sleep", "waitFor", "files", "log", "toast",
  "keyevent", "input", "setScreenMetrics", "engines", "events", "floaty",
  "ui", "threads", "http", "shell", "root", "selector", "UiSelector"
];
var out = {timestamp: Date.now(), api: {}, width: device.width, height: device.height};
names.forEach(function (n) {
  try { out.api[n] = typeof eval(n); }
  catch (e) { out.api[n] = "error:" + String(e); }
});
try { out.activity = currentActivity(); } catch (e) { out.activity = "error:" + String(e); }
try { out.package = app.getPackageName ? app.getPackageName("Meta") : null; } catch (e) { out.package = "error:" + String(e); }
files.createDirIfNotExists("/sdcard/socialai_zero");
files.write("/sdcard/socialai_zero/autox_api_probe.json", JSON.stringify(out, null, 2));
console.log("probe written");
toast("AutoX probe done");
