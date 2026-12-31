package com.aipod.news;

import android.content.Context;
import android.content.SharedPreferences;

public class ProgressStore {
    private final SharedPreferences prefs;

    public ProgressStore(Context ctx) {
        prefs = ctx.getApplicationContext().getSharedPreferences("progress", Context.MODE_PRIVATE);
    }

    public long getPosition(String episodeId) {
        return prefs.getLong("pos_" + episodeId, 0L);
    }

    public void setPosition(String episodeId, long posMs) {
        prefs.edit().putLong("pos_" + episodeId, Math.max(0L, posMs)).apply();
    }

    public void clear(String episodeId) {
        prefs.edit().remove("pos_" + episodeId).apply();
    }

    public void clearAll() {
        prefs.edit().clear().apply();
    }

    public boolean isFinished(String episodeId, long durationMs) {
        if (durationMs <= 0) return false;
        return getPosition(episodeId) >= durationMs * 95 / 100;
    }
}
