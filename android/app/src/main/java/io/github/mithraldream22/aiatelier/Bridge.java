package io.github.mithraldream22.aiatelier;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.webkit.JavascriptInterface;
import android.webkit.MimeTypeMap;
import android.widget.Toast;

import androidx.core.content.FileProvider;

import java.io.File;

/** window.AndroidAtelier in the web interface: what a browser page can't do on its own. */
public class Bridge {
    private static final String FILES = "io.github.mithraldream22.aiatelier.files";
    private final Activity act;

    Bridge(Activity act) { this.act = act; }

    private Uri uri(String path) {
        return FileProvider.getUriForFile(act, FILES, new File(path));
    }

    private static String mime(String name) {
        String ext = MimeTypeMap.getFileExtensionFromUrl(name == null ? "" : name.replace(' ', '_'));
        String m = ext == null ? null : MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext.toLowerCase());
        return m != null ? m : "image/*";
    }

    @JavascriptInterface
    public void openWith(String path, String name) {
        act.runOnUiThread(() -> {
            try {
                Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(uri(path), mime(name))
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                act.startActivity(Intent.createChooser(i, "Open with"));
            } catch (Exception e) { toast("Can't open it: " + e.getMessage()); }
        });
    }

    @JavascriptInterface
    public void share(String path, String name) {
        act.runOnUiThread(() -> {
            try {
                Uri u = uri(path);
                Intent i = new Intent(Intent.ACTION_SEND).setType(mime(name)).putExtra(Intent.EXTRA_STREAM, u)
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                i.setClipData(ClipData.newRawUri(name, u));
                act.startActivity(Intent.createChooser(i, "Share"));
            } catch (Exception e) { toast("Can't share it: " + e.getMessage()); }
        });
    }

    @JavascriptInterface
    public void copyImage(String path, String name) {
        act.runOnUiThread(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) act.getSystemService(Context.CLIPBOARD_SERVICE);
                cm.setPrimaryClip(ClipData.newUri(act.getContentResolver(), name, uri(path)));
            } catch (Exception e) { toast("Copying failed: " + e.getMessage()); }
        });
    }

    @JavascriptInterface
    public void openUrl(String url) {
        act.runOnUiThread(() -> {
            try { act.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); } catch (Exception ignored) { }
        });
    }

    private void toast(String s) { Toast.makeText(act, s, Toast.LENGTH_LONG).show(); }
}
