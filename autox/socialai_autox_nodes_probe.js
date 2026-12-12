/* Diagnostic: dump observed nodes and activity metadata to a JSON file. */
var OUT = "/sdcard/Download/socialai_autox_nodes_probe.json";

function prop(node, name) {
    try {
        var v = node[name]();
        return v == null ? "" : String(v);
    } catch (e) { return ""; }
}

function boundsOf(node) {
    try {
        var b = node.bounds();
        if (!b) return null;
        return [Number(b.left), Number(b.top), Number(b.right), Number(b.bottom)];
    } catch (e) { return null; }
}

function main() {
    var out = {
        at: Date.now() / 1000,
        currentActivity: currentActivity(),
        currentPackage: currentPackage(),
        device: {width: device.width, height: device.height},
        nodes: []
    };
    var classes = [
        "android.widget.TextView",
        "android.widget.EditText",
        "android.widget.Button",
        "android.widget.ImageView",
        "android.widget.FrameLayout",
        "android.widget.RelativeLayout",
        "android.view.ViewGroup",
        "android.view.View"
    ];
    for (var c = 0; c < classes.length; c++) {
        var nodes = [];
        try { nodes = className(classes[c]).find(); } catch (e) { continue; }
        for (var i = 0; i < nodes.length && out.nodes.length < 500; i++) {
            var n = nodes[i];
            var text = prop(n, "text");
            var desc = prop(n, "desc");
            var clickable = prop(n, "clickable");
            var b = boundsOf(n);
            out.nodes.push({
                cls: classes[c],
                text: text,
                desc: desc,
                pkg: prop(n, "pkg"),
                bounds: b,
                clickable: clickable
            });
        }
    }
    files.write(OUT, JSON.stringify(out));
}

main();
