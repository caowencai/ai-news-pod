package com.aipod.news;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

public class Episode {
    public String id = "";
    public String title = "";
    public String date = "";
    public String slot = "";
    public String description = "";
    public String audio = "";
    public long durationSec = 0;
    public long size = 0;

    public static Episode fromJson(JSONObject o) {
        if (o == null) return null;
        Episode ep = new Episode();
        ep.id = o.optString("id", "");
        ep.title = o.optString("title", "");
        ep.date = o.optString("date", "");
        ep.slot = o.optString("slot", "");
        ep.description = o.optString("description", "");
        ep.audio = o.optString("audio", "");
        ep.durationSec = o.optLong("duration_sec", 0);
        ep.size = o.optLong("size", 0);
        if (ep.id.isEmpty() || ep.audio.isEmpty()) return null;
        return ep;
    }

    public static List<Episode> parseEpisodes(String json) throws Exception {
        JSONObject root = new JSONObject(json);
        JSONArray arr = root.optJSONArray("episodes");
        List<Episode> out = new ArrayList<Episode>();
        if (arr == null) return out;
        for (int i = 0; i < arr.length(); i++) {
            Episode ep = fromJson(arr.optJSONObject(i));
            if (ep != null) out.add(ep);
        }
        return out;
    }

    public String slotLabel() {
        return "pm".equals(slot) ? "晚间版" : "早间版";
    }
}
