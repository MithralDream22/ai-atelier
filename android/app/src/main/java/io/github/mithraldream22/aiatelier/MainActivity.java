package io.github.mithraldream22.aiatelier;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

public class MainActivity extends Activity {
    private static final int BG = 0xFF16171A;
    private FrameLayout root;
    private WebView web;
    private View permissionView;
    private boolean loaded = false, starting = false;

    @SuppressLint({"SetJavaScriptEnabled", "JavascriptInterface"})
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        web = new WebView(this);
        web.setBackgroundColor(BG);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setSupportMultipleWindows(false);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Bridge(this), "AndroidAtelier");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if ("127.0.0.1".equals(u.getHost())) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                return true;
            }
            @Override
            public void onPageFinished(WebView v, String url) { if (url.startsWith("http")) loaded = true; }
        });
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
        showMessage("Starting AI Atelier…");
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (!AtelierApp.hasStorage(this)) { showPermissionScreen(); return; }
        hidePermissionScreen();
        if (loaded) {
            AtelierApp.rescan();
            web.evaluateJavascript("window.androidResume && androidResume()", null);
        } else startServer();
    }

    private void startServer() {
        if (starting) return;
        starting = true;
        new Thread(() -> {
            try {
                int port = AtelierApp.ensureServer(this);
                runOnUiThread(() -> web.loadUrl("http://127.0.0.1:" + port + "/"));
            } catch (Exception e) {
                String msg = String.valueOf(e.getMessage());
                runOnUiThread(() -> showMessage("AI Atelier could not start:\n\n" + msg));
            } finally {
                starting = false;
            }
        }, "atelier-start").start();
    }

    private void showMessage(String text) {
        String html = "<html><body style='background:#16171a;color:#e7e7ea;font-family:sans-serif;padding:24px;white-space:pre-wrap'>"
                + android.text.Html.escapeHtml(text) + "</body></html>";
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    // ------------------------------------------------------------------ storage permission
    private void showPermissionScreen() {
        if (permissionView != null) return;
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(BG);
        int pad = dp(32);
        box.setPadding(pad, pad, pad, pad);
        TextView title = new TextView(this);
        title.setText("AI Atelier needs access to your files");
        title.setTextColor(Color.WHITE);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        title.setGravity(Gravity.CENTER);
        TextView body = new TextView(this);
        body.setText("It reads the images in the folders you add (Pictures, Download and DCIM to start with) to show, "
                + "search and sort them. Nothing leaves your phone, and image files are only changed when you move or "
                + "delete them yourself.\n\nOn the next screen, turn on \u201cAllow access to manage all files\u201d.");
        body.setTextColor(0xFFC9CBD1);
        body.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        body.setGravity(Gravity.CENTER);
        body.setPadding(0, dp(14), 0, dp(22));
        Button go = new Button(this);
        go.setText("Allow access");
        go.setOnClickListener(v -> requestStorage());
        box.addView(title);
        box.addView(body);
        box.addView(go);
        permissionView = box;
        root.addView(box, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void hidePermissionScreen() {
        if (permissionView != null) { root.removeView(permissionView); permissionView = null; }
    }

    private void requestStorage() {
        if (Build.VERSION.SDK_INT >= 30) {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } catch (Exception e) {
                startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
            }
        } else {
            requestPermissions(new String[]{Manifest.permission.READ_EXTERNAL_STORAGE,
                    Manifest.permission.WRITE_EXTERNAL_STORAGE}, 1);
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        onResume();
    }

    // ------------------------------------------------------------------ back button
    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {
        if (!loaded) { super.onBackPressed(); return; }
        web.evaluateJavascript("(window.androidBack && androidBack()) ? 'yes' : 'no'", v -> {
            if (!"\"yes\"".equals(v)) moveTaskToBack(true);
        });
    }

    private int dp(int v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }
}
