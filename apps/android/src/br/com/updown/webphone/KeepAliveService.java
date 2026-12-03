package br.com.updown.webphone;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.IBinder;

/** Mantém o app vivo em segundo plano (notificação fixa) para o webphone seguir registrado e receber chamadas. */
public class KeepAliveService extends Service {
    @Override
    @SuppressWarnings("deprecation")
    public int onStartCommand(Intent intent, int flags, int startId) {
        int immutable = 0x04000000; // PendingIntent.FLAG_IMMUTABLE (exigido no Android 12+)
        PendingIntent open = PendingIntent.getActivity(this, 1,
            new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_UPDATE_CURRENT | immutable);
        PendingIntent setup = PendingIntent.getActivity(this, 3,
            new Intent(this, MainActivity.class).putExtra("setup", true).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_UPDATE_CURRENT | immutable);
        Notification n = MainActivity.builder(this, "status", "Webphone ativo", 2 /* IMPORTANCE_LOW */)
            .setSmallIcon(android.R.drawable.sym_action_call)
            .setContentTitle("UPDOWN Webphone ativo")
            .setContentText("Pronto para receber ligações")
            .setOngoing(true)
            .setPriority(Notification.PRIORITY_LOW)
            .setContentIntent(open)
            .addAction(android.R.drawable.ic_menu_preferences, "Trocar servidor", setup)
            .build();
        try {
            startForeground(1, n);
        } catch (RuntimeException e) { // Android 12+ pode recusar reiniciar em segundo plano; volta ao abrir o app
            stopSelf();
            return START_NOT_STICKY;
        }
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
