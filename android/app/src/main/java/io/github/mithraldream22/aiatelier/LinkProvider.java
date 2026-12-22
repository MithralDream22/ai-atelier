package io.github.mithraldream22.aiatelier;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;

import java.io.ByteArrayOutputStream;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * Atelier Link on Android: how Comix Assembly reaches AI Atelier's library on the same phone.
 *
 * Every request goes through this provider (a binder call), which forwards it to the library server
 * running in this app's process. Going through the provider also wakes AI Atelier when Android has
 * stopped or frozen it in the background. Routes and answers are the ones in docs/LINK.md.
 *
 *  call("request", null, {method, route, body}) -> {status:int, body:String (JSON)}
 *  call("link", null, null)                      -> {json: link.json contents (port, token…)}
 *  openFile(content://io.github.mithraldream22.aiatelier.link/thumb/<id> or /file/<id>) -> the bytes
 *
 * Only the companion apps listed in ALLOWED may call it (checked by the caller's package, which
 * Android vouches for), and they must hold the LINK permission.
 */
public class LinkProvider extends ContentProvider {
    private static final Set<String> ALLOWED = new HashSet<>(Arrays.asList(
            "io.github.mithraldream22.comixassembly",
            "io.github.mithraldream22.aiatelier",
            "com.android.shell"));          // adb, for testing: it can read your files anyway

    @Override
    public boolean onCreate() { return true; }

    private void checkCaller() {
        String pkg = getCallingPackage();
        if (pkg == null || !ALLOWED.contains(pkg)) throw new SecurityException("Not a companion app: " + pkg);
    }

    private int server() throws Exception {
        if (!AtelierApp.hasStorage(getContext()))
            throw new IllegalStateException("Open AI Atelier once and allow access to your files");
        return AtelierApp.ensureServer(getContext());
    }

    @Override
    public Bundle call(String method, String arg, Bundle extras) {
        checkCaller();
        Bundle out = new Bundle();
        try {
            int port = server();
            if ("link".equals(method)) {
                out.putString("json", AtelierApp.linkInfo());
                return out;
            }
            if (!"request".equals(method)) throw new IllegalArgumentException("Unknown method " + method);
            String verb = extras != null && extras.getString("method") != null ? extras.getString("method") : "GET";
            String route = extras != null && extras.getString("route") != null ? extras.getString("route") : (arg == null ? "info" : arg);
            String body = extras != null ? extras.getString("body") : null;
            HttpURLConnection c = open(port, route);
            c.setRequestMethod(verb);
            if ("POST".equals(verb)) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                try (OutputStream o = c.getOutputStream()) {
                    o.write((body == null ? "{}" : body).getBytes(StandardCharsets.UTF_8));
                }
            }
            int status = c.getResponseCode();
            InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
            out.putInt("status", status);
            out.putString("body", in == null ? "" : new String(readAll(in), StandardCharsets.UTF_8));
            c.disconnect();
        } catch (Exception e) {
            out.putInt("status", 503);
            out.putString("error", String.valueOf(e.getMessage()));
        }
        return out;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        checkCaller();
        String route = uri.getPath() == null ? "" : uri.getPath().replaceFirst("^/", "");
        if (!(route.startsWith("thumb/") || route.startsWith("file/"))) throw new FileNotFoundException(route);
        final HttpURLConnection c;
        try {
            c = open(server(), route);
            if (c.getResponseCode() != 200) throw new FileNotFoundException(route + ": " + c.getResponseCode());
        } catch (FileNotFoundException e) {
            throw e;
        } catch (Exception e) {
            throw new FileNotFoundException(String.valueOf(e.getMessage()));
        }
        try {
            ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createReliablePipe();
            new Thread(() -> {
                try (InputStream in = c.getInputStream();
                     OutputStream o = new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])) {
                    byte[] buf = new byte[65536];
                    int n;
                    while ((n = in.read(buf)) > 0) o.write(buf, 0, n);
                } catch (IOException ignored) {
                } finally { c.disconnect(); }
            }, "atelier-link-file").start();
            return pipe[0];
        } catch (IOException e) {
            throw new FileNotFoundException(e.getMessage());
        }
    }

    @Override
    public String getType(Uri uri) {
        String p = uri.getPath() == null ? "" : uri.getPath();
        return p.startsWith("/thumb/") ? "image/*" : p.startsWith("/file/") ? "image/*" : null;
    }

    private static HttpURLConnection open(int port, String route) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL("http://127.0.0.1:" + port + "/api/link/" + route).openConnection();
        c.setRequestProperty("X-Atelier-Token", AtelierApp.token());
        c.setConnectTimeout(5000);
        c.setReadTimeout(120000);
        return c;
    }

    private static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[65536];
        int n;
        while ((n = in.read(buf)) > 0) b.write(buf, 0, n);
        in.close();
        return b.toByteArray();
    }

    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) { return null; }
    @Override public Uri insert(Uri u, ContentValues v) { return null; }
    @Override public int delete(Uri u, String s, String[] a) { return 0; }
    @Override public int update(Uri u, ContentValues v, String s, String[] a) { return 0; }
}
