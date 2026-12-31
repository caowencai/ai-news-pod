package com.aipod.news;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.ArrayList;
import java.util.List;

public class Config {
    private static final String PREFS = "settings";

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public static List<String> defaultSources(Context ctx) {
        String[] arr = ctx.getResources().getStringArray(R.array.default_sources);
        List<String> out = new ArrayList<String>();
        for (String s : arr) out.add(s);
        return out;
    }

    public static List<String> sources(Context ctx) {
        String text = prefs(ctx).getString("sources", "");
        List<String> out = new ArrayList<String>();
        if (text != null) {
            for (String line : text.split("\n")) {
                String s = line.trim();
                if (!s.isEmpty()) out.add(s);
            }
        }
        return out.isEmpty() ? defaultSources(ctx) : out;
    }

    public static String sourcesText(Context ctx) {
        StringBuilder sb = new StringBuilder();
        for (String s : sources(ctx)) {
            if (sb.length() > 0) sb.append('\n');
            sb.append(s);
        }
        return sb.toString();
    }

    public static void setSources(Context ctx, String text) {
        prefs(ctx).edit().putString("sources", text == null ? "" : text.trim()).apply();
    }

    public static boolean autoDownload(Context ctx) {
        return prefs(ctx).getBoolean("auto_download", false);
    }

    public static void setAutoDownload(Context ctx, boolean v) {
        prefs(ctx).edit().putBoolean("auto_download", v).apply();
    }

    public static float speed(Context ctx) {
        return prefs(ctx).getFloat("speed", 1.0f);
    }

    public static void setSpeed(Context ctx, float v) {
        prefs(ctx).edit().putFloat("speed", v).apply();
    }

    public static long lastRefresh(Context ctx) {
        return prefs(ctx).getLong("last_refresh", 0L);
    }

    public static void setLastRefresh(Context ctx, long ms) {
        prefs(ctx).edit().putLong("last_refresh", ms).apply();
    }
}
