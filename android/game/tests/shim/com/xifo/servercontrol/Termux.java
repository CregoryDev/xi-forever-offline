package com.xifo.servercontrol;

import android.app.PendingIntent;
import android.content.Context;

public final class Termux {
    public static String[] command;

    static void send(Context context, String[] args, PendingIntent reply, boolean fromBackground) {
        command = args;
    }
}
