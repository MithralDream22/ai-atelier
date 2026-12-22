package io.github.mithraldream22.aiatelier;

import android.Manifest;
import android.app.Application;
import android.content.Context;
import android.content.pm.PackageManager;
import android.content.res.AssetManager;
import android.os.Build;
import android.os.Environment;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/** Starts Python once per process and, on demand, AI Atelier's library server inside it. */
public class AtelierApp extends Application {
    private static final Object LOCK = new Object();
    private static volatile int port = 0;
    private static volatile String token = "";

    @Override
    public void onCreate() {
        super.onCreate();
        if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
    }

    public static boolean hasStorage(Context c) {
        if (Build.VERSION.SDK_INT >= 30) return Environment.isExternalStorageManager();
        return c.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED;
    }

    public static int port() { return port; }
    public static String token() { return token; }

    /** Starts the server if it isn't running yet (blocking) and returns its port. */
    public static int ensureServer(Context ctx) throws Exception {
        synchronized (LOCK) {
            if (port > 0) return port;
            Context c = ctx.getApplicationContext();
            if (!Python.isStarted()) Python.start(new AndroidPlatform(c));
            Python py = Python.getInstance();
            File web = new File(c.getFilesDir(), "static");
            copyStaticIfNeeded(c, web);
            py.getModule("os").get("environ").callAttr("__setitem__", "ATELIER_STATIC", web.getAbsolutePath());
            String data = new File(c.getFilesDir(), "library").getAbsolutePath();
            String root = Environment.getExternalStorageDirectory().getAbsolutePath();
            PyObject mod = py.getModule("atelier.android");
            int p = mod.callAttr("start", data, root).toInt();
            JSONObject info = new JSONObject(mod.callAttr("link_info").toString());
            token = info.optString("token", "");
            port = p;
            return p;
        }
    }

    public static void rescan() {
        if (port > 0) {
            try { Python.getInstance().getModule("atelier.android").callAttr("rescan"); } catch (Exception ignored) { }
        }
    }

    public static String linkInfo() {
        return Python.getInstance().getModule("atelier.android").callAttr("link_info").toString();
    }

    // ------------------------------------------------------------------ web interface files
    private static void copyStaticIfNeeded(Context c, File dest) throws IOException {
        String stamp;
        try {
            stamp = String.valueOf(c.getPackageManager().getPackageInfo(c.getPackageName(), 0).lastUpdateTime);
        } catch (PackageManager.NameNotFoundException e) { stamp = "0"; }
        File mark = new File(dest, ".installed");
        if (mark.exists() && stamp.equals(readSmall(mark))) return;
        deleteTree(dest);
        copyAssetDir(c.getAssets(), "static", dest);
        try (OutputStream o = new FileOutputStream(mark)) { o.write(stamp.getBytes("UTF-8")); }
    }

    private static void copyAssetDir(AssetManager am, String path, File dest) throws IOException {
        String[] kids = am.list(path);
        if (kids == null || kids.length == 0) {                 // a file
            dest.getParentFile().mkdirs();
            try (InputStream in = am.open(path); OutputStream out = new FileOutputStream(dest)) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            }
            return;
        }
        dest.mkdirs();
        for (String k : kids) copyAssetDir(am, path + "/" + k, new File(dest, k));
    }

    private static String readSmall(File f) {
        try (InputStream in = new java.io.FileInputStream(f)) {
            byte[] b = new byte[64];
            int n = in.read(b);
            return n > 0 ? new String(b, 0, n, "UTF-8") : "";
        } catch (IOException e) { return ""; }
    }

    private static void deleteTree(File f) {
        File[] kids = f.listFiles();
        if (kids != null) for (File k : kids) deleteTree(k);
        f.delete();
    }
}
