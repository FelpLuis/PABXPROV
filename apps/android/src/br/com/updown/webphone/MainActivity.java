package br.com.updown.webphone;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslCertificate;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.InputStream;
import java.security.MessageDigest;
import java.util.HashMap;

/** UPDOWN Webphone: abre o /webphone do servidor PABX num WebView do sistema (não depende do app Chrome). */
public class MainActivity extends Activity {
    static final String PREFS = "webphone";
    static final int CALL_NOTIFICATION = 2;
    static final String[] MEDIA = {Manifest.permission.RECORD_AUDIO, Manifest.permission.CAMERA};
    static final String POST_NOTIFICATIONS = "android.permission.POST_NOTIFICATIONS"; // Android 13+
    /** Webphone embutido no APK (assets/web) para usar com outros PABX, sem servidor UPDOWN. */
    static final String LOCAL = "https://appassets.updown";

    private SharedPreferences prefs;
    private WebView web;
    private PermissionRequest pending;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        // barras do sistema na cor do app (não parece um navegador)
        getWindow().setStatusBarColor(Color.parseColor("#1b0688"));
        getWindow().setNavigationBarColor(Color.parseColor("#050816"));
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(new String[]{MEDIA[0], MEDIA[1], POST_NOTIFICATIONS}, 1);
        else if (Build.VERSION.SDK_INT >= 23 && !hasMedia()) requestPermissions(MEDIA, 1);
        startService(new Intent(this, KeepAliveService.class));
        askBatteryExemption();
        if ((server().isEmpty() && !local()) || getIntent().getBooleanExtra("setup", false)) showSetup(null);
        else showWebphone();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (intent.getBooleanExtra("setup", false)) showSetup(null);
    }

    private String server() { return prefs.getString("server", ""); }
    private boolean local() { return prefs.getBoolean("local", false); }

    private boolean hasMedia() {
        if (Build.VERSION.SDK_INT < 23) return true;
        for (String p : MEDIA) if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) return false;
        return true;
    }

    /** Sem isso o Android corta a rede em modo soneca e o webphone deixa de receber ligações. */
    private void askBatteryExemption() {
        if (Build.VERSION.SDK_INT < 23 || prefs.getBoolean("asked_battery", false)) return;
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        prefs.edit().putBoolean("asked_battery", true).apply();
        if (pm.isIgnoringBatteryOptimizations(getPackageName())) return;
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
        } catch (Exception ignored) { }
    }

    static String normalize(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) return "";
        if (!s.matches("(?i)^https?://.*")) s = "https://" + s;
        Uri u = Uri.parse(s);
        if (u.getHost() == null || u.getHost().isEmpty()) return "";
        return u.getScheme().toLowerCase() + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
    }

    private void showSetup(String error) {
        if (web != null) { web.destroy(); web = null; }
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(64, 64, 64, 64);
        box.setBackgroundColor(Color.parseColor("#1b0688"));
        TextView title = new TextView(this);
        title.setText("UPDOWN Webphone");
        title.setTextColor(Color.WHITE);
        title.setTextSize(24);
        title.setGravity(Gravity.CENTER);
        TextView sub = new TextView(this);
        sub.setText("Informe o endereço do seu PABX");
        sub.setTextColor(Color.parseColor("#c2cad8"));
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, 8, 0, 40);
        final EditText input = new EditText(this);
        input.setHint("https://190.111.110.14:48443");
        input.setText(server());
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(Color.parseColor("#98a2b3"));
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setSingleLine(true);
        Button go = new Button(this);
        go.setText("Conectar");
        final TextView err = new TextView(this);
        err.setTextColor(Color.parseColor("#f07172"));
        err.setPadding(0, 24, 0, 0);
        if (error != null) err.setText("Não foi possível conectar: " + error);
        go.setOnClickListener(new android.view.View.OnClickListener() {
            @Override public void onClick(android.view.View v) {
                String s = normalize(input.getText().toString());
                if (s.isEmpty()) { err.setText("Endereço inválido"); return; }
                SharedPreferences.Editor e = prefs.edit().putString("server", s).putBoolean("local", false);
                if (!s.equals(server())) e.remove("fingerprint"); // servidor novo: confirma o certificado de novo
                e.apply();
                showWebphone();
            }
        });
        box.addView(title);
        box.addView(sub);
        box.addView(input);
        Button other = new Button(this);
        other.setText("Usar com outro PABX (conta SIP)");
        other.setOnClickListener(new android.view.View.OnClickListener() {
            @Override public void onClick(android.view.View v) {
                prefs.edit().putBoolean("local", true).apply();
                showWebphone();
            }
        });
        box.addView(go);
        box.addView(other);
        box.addView(err);
        setContentView(box);
    }

    private void showWebphone() {
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#050816"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setTextZoom(100); // fonte grande do sistema não quebra o teclado
        web.setOverScrollMode(WebView.OVER_SCROLL_NEVER);
        web.setVerticalScrollBarEnabled(false);
        web.setHorizontalScrollBarEnabled(false);
        web.setHapticFeedbackEnabled(true);
        s.setUserAgentString(s.getUserAgentString() + " UPDOWNWebphoneAndroid/1.0");
        web.addJavascriptInterface(new Bridge(), "PabxNative");
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(new Runnable() { @Override public void run() {
                    if (!sameHost(request.getOrigin().toString())) { request.deny(); return; }
                    if (hasMedia()) request.grant(request.getResources());
                    else { pending = request; if (Build.VERSION.SDK_INT >= 23) requestPermissions(MEDIA, 2); }
                }});
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (!"appassets.updown".equals(u.getHost())) return null;
                return asset(u.getPath());
            }

            @Override public void onReceivedSslError(WebView view, final SslErrorHandler handler, SslError error) {
                if (!sameHost(error.getUrl())) { handler.cancel(); return; }
                final String fp = fingerprint(error.getCertificate());
                String saved = prefs.getString("fingerprint", "");
                if (fp != null && fp.equals(saved)) { handler.proceed(); return; }
                if (!saved.isEmpty() || fp == null) {
                    handler.cancel();
                    new AlertDialog.Builder(MainActivity.this).setTitle("Certificado diferente")
                        .setMessage("O certificado do servidor mudou e a conexão foi bloqueada por segurança.\n\nEsperado: " + saved
                            + "\nRecebido: " + fp + "\n\nSe o servidor foi reinstalado, troque o servidor pela notificação do app.")
                        .setPositiveButton("OK", null).show();
                    return;
                }
                new AlertDialog.Builder(MainActivity.this).setTitle("Confirmar certificado do servidor")
                    .setMessage("O servidor usa um certificado próprio. Confira com o administrador se a impressão digital é esta:\n\n"
                        + fp + "\n\nEla será lembrada e qualquer mudança será bloqueada.")
                    .setCancelable(false)
                    .setPositiveButton("Confiar", new DialogInterface.OnClickListener() {
                        @Override public void onClick(DialogInterface d, int w) { prefs.edit().putString("fingerprint", fp).apply(); handler.proceed(); }
                    })
                    .setNegativeButton("Cancelar", new DialogInterface.OnClickListener() {
                        @Override public void onClick(DialogInterface d, int w) { handler.cancel(); showSetup("certificado não confirmado"); }
                    }).show();
            }

            @SuppressWarnings("deprecation")
            @Override public void onReceivedError(WebView view, int code, String description, String failingUrl) {
                if (failingUrl != null && failingUrl.startsWith(server())) showSetup(description);
            }
        });
        setContentView(web);
        web.loadUrl((local() ? LOCAL : server()) + "/webphone");
    }

    static final HashMap<String, String> MIME = new HashMap<String, String>();
    static {
        MIME.put("html", "text/html"); MIME.put("js", "text/javascript"); MIME.put("css", "text/css");
        MIME.put("png", "image/png"); MIME.put("svg", "image/svg+xml"); MIME.put("json", "application/json");
        MIME.put("webmanifest", "application/manifest+json");
    }

    /** Mapeia https://appassets.updown/... para os arquivos do webphone dentro do APK. */
    private WebResourceResponse asset(String path) {
        if (path == null || path.equals("/") || path.equals("/webphone")) path = "/index.html";
        else if (path.startsWith("/static/")) path = path.substring("/static".length());
        if (path.startsWith("/api/") || path.contains("..")) return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", null, null);
        try {
            InputStream in = getAssets().open("web" + path);
            String ext = path.substring(path.lastIndexOf('.') + 1);
            String mime = MIME.containsKey(ext) ? MIME.get(ext) : "application/octet-stream";
            return new WebResourceResponse(mime, "utf-8", in);
        } catch (Exception e) {
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", null, null);
        }
    }

    private boolean sameHost(String url) {
        if (url != null && url.startsWith(LOCAL)) return local();
        Uri a = Uri.parse(url), b = Uri.parse(server());
        return a.getHost() != null && a.getHost().equalsIgnoreCase(b.getHost()) && a.getPort() == b.getPort();
    }

    /** SHA-256 do certificado (DER), no mesmo formato "AA:BB:..." mostrado no Windows. */
    static String fingerprint(SslCertificate cert) {
        try {
            byte[] der = SslCertificate.saveState(cert).getByteArray("x509-certificate");
            if (der == null) return null;
            byte[] h = MessageDigest.getInstance("SHA-256").digest(der);
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < h.length; i++) sb.append(i > 0 ? ":" : "").append(String.format("%02X", h[i]));
            return sb.toString();
        } catch (Exception e) {
            return null;
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        if (pending != null) {
            if (hasMedia()) pending.grant(pending.getResources()); else pending.deny();
            pending = null;
        }
    }

    @Override
    public void onBackPressed() { moveTaskToBack(true); } // continua registrado para receber ligações

    /** Chamado pelo webphone.js (window.PabxNative). */
    class Bridge {
        @JavascriptInterface public void incoming(final String who) {
            runOnUiThread(new Runnable() { @Override public void run() { notifyCall(who); }});
        }
        @JavascriptInterface public void ended() {
            ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).cancel(CALL_NOTIFICATION);
        }
    }

    /** Notification.Builder com canal (Android 8+), criado por reflexão: a API 23 usada na compilação não tem NotificationChannel. */
    @SuppressWarnings("deprecation")
    static Notification.Builder builder(Context ctx, String channel, String name, int importance) {
        if (Build.VERSION.SDK_INT >= 26) {
            try {
                Class<?> chCls = Class.forName("android.app.NotificationChannel");
                Object ch = chCls.getConstructor(String.class, CharSequence.class, int.class).newInstance(channel, name, importance);
                NotificationManager nm = (NotificationManager) ctx.getSystemService(NOTIFICATION_SERVICE);
                NotificationManager.class.getMethod("createNotificationChannel", chCls).invoke(nm, ch);
                return Notification.Builder.class.getConstructor(Context.class, String.class).newInstance(ctx, channel);
            } catch (Exception ignored) { }
        }
        return new Notification.Builder(ctx);
    }

    @SuppressWarnings("deprecation")
    private void notifyCall(String who) {
        Intent open = new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_UPDATE_CURRENT | 0x04000000 /* FLAG_IMMUTABLE */);
        Notification n = builder(this, "calls", "Chamadas recebidas", 4 /* IMPORTANCE_HIGH */)
            .setSmallIcon(android.R.drawable.sym_call_incoming)
            .setContentTitle("Chamada recebida")
            .setContentText(who)
            .setCategory(Notification.CATEGORY_CALL)
            .setPriority(Notification.PRIORITY_MAX)
            .setDefaults(Notification.DEFAULT_ALL)
            .setAutoCancel(true)
            .setContentIntent(pi)
            .setFullScreenIntent(pi, true)
            .build();
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(CALL_NOTIFICATION, n);
    }
}
