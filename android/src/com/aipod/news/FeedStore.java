package com.aipod.news;

import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

public class FeedStore {
    private final Context ctx;
    private final List<String> bases;
    private volatile String lastSource = "本地缓存";
    private volatile String currentBase;

    public FeedStore(Context ctx, List<String> bases) {
        this.ctx = ctx.getApplicationContext();
        this.bases = bases;
        this.currentBase = bases.isEmpty() ? "" : bases.get(0);
    }

    public String lastSource() {
        return lastSource;
    }

    private File cacheFile() {
        return new File(ctx.getFilesDir(), "episodes.json");
    }

    private static String readFile(File f) throws IOException {
        FileInputStream in = new FileInputStream(f);
        try {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return new String(bos.toByteArray(), StandardCharsets.UTF_8);
        } finally {
            in.close();
        }
    }

    public List<Episode> loadCached() {
        try {
            File f = cacheFile();
            if (!f.exists()) return new ArrayList<Episode>();
            return Episode.parseEpisodes(readFile(f));
        } catch (Exception e) {
            return new ArrayList<Episode>();
        }
    }

    public List<Episode> refresh() throws IOException {
        IOException last = null;
        String bestBody = null;
        String bestBase = null;
        String bestUpdated = "";
        List<Episode> bestEps = null;
        for (String base : bases) {
            String b = trimSlashes(base);
            if (b.isEmpty()) continue;
            try {
                String body = Http.getString(b + "/episodes.json", 10000);
                String updated = "";
                try {
                    updated = new org.json.JSONObject(body).optString("updated_at", "");
                } catch (Exception ignored) {
                }
                List<Episode> eps = Episode.parseEpisodes(body);
                if (bestEps == null || updated.compareTo(bestUpdated) > 0) {
                    bestBody = body;
                    bestBase = b;
                    bestUpdated = updated;
                    bestEps = eps;
                }
            } catch (Exception e) {
                last = (e instanceof IOException) ? (IOException) e : new IOException(e);
            }
        }
        if (bestEps == null) throw last != null ? last : new IOException("没有可用的订阅源地址");
        try {
            File tmp = new File(ctx.getFilesDir(), "episodes.json.tmp");
            FileOutputStream out = new FileOutputStream(tmp);
            out.write(bestBody.getBytes(StandardCharsets.UTF_8));
            out.close();
            File dst = cacheFile();
            if (dst.exists()) dst.delete();
            if (!tmp.renameTo(dst)) throw new IOException("cache write failed");
        } catch (Exception ignored) {
        }
        currentBase = bestBase;
        if (bestBase.contains("jsdelivr")) lastSource = "jsDelivr";
        else if (bestBase.contains("raw.githubusercontent")) lastSource = "raw.githubusercontent";
        else lastSource = "GitHub Pages";
        return bestEps;
    }

    public String audioUrl(String audioRel) {
        String base = currentBase;
        if (base == null || base.isEmpty()) base = bases.isEmpty() ? "" : bases.get(0);
        while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
        String rel = audioRel;
        while (rel.startsWith("/")) rel = rel.substring(1);
        return base + "/" + rel;
    }

    private static String trimSlashes(String s) {
        String t = s == null ? "" : s.trim();
        while (t.endsWith("/")) t = t.substring(0, t.length() - 1);
        return t;
    }

    public List<String> audioCandidates(String audioRel) {
        String rel = audioRel == null ? "" : audioRel;
        while (rel.startsWith("/")) rel = rel.substring(1);
        List<String> ordered = new ArrayList<String>();
        List<String> all = new ArrayList<String>();
        all.add(currentBase);
        all.addAll(bases);
        for (String b : all) {
            String t = trimSlashes(b);
            if (!t.isEmpty() && t.contains("jsdelivr") && !ordered.contains(t)) ordered.add(t);
        }
        for (String b : all) {
            String t = trimSlashes(b);
            if (!t.isEmpty() && !ordered.contains(t)) ordered.add(t);
        }
        List<String> urls = new ArrayList<String>();
        for (String b : ordered) urls.add(b + "/" + rel);
        return urls;
    }

    public static long probeSize(String url) {
        java.net.HttpURLConnection c = null;
        try {
            c = Http.open(url, 6000, 6000);
            c.setRequestProperty("Range", "bytes=0-0");
            int code = c.getResponseCode();
            if (code != 200 && code != 206) return -1;
            String cr = c.getHeaderField("Content-Range");
            if (cr != null && cr.contains("/")) {
                try {
                    return Long.parseLong(cr.substring(cr.lastIndexOf('/') + 1).trim());
                } catch (Exception ignored) {
                }
            }
            long len = c.getContentLengthLong();
            if (code == 206 && len == 1 && cr == null) return -1;
            return len;
        } catch (Exception e) {
            return -1;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    public List<String> streamUrls(Episode ep) {
        List<String> cands = audioCandidates(ep.audio);
        List<String> matched = new ArrayList<String>();
        List<String> others = new ArrayList<String>();
        for (String u : cands) {
            long sz = probeSize(u);
            if (sz > 0) {
                boolean ok = ep.size <= 0 || Math.abs(sz - ep.size) <= Math.max(300000L, ep.size / 50);
                if (ok) matched.add(u); else others.add(u);
            }
        }
        List<String> out = new ArrayList<String>(matched);
        out.addAll(others);
        if (out.isEmpty()) out.addAll(cands);
        return out;
    }

    public static File audioFile(Context ctx, String episodeId) {
        File dir = ctx.getExternalFilesDir("episodes");
        if (dir == null) dir = new File(ctx.getFilesDir(), "episodes");
        if (!dir.exists()) dir.mkdirs();
        return new File(dir, episodeId + ".mp3");
    }

    public static List<File> allDownloaded(Context ctx) {
        File dir = ctx.getExternalFilesDir("episodes");
        if (dir == null || !dir.exists()) return Collections.emptyList();
        List<File> out = new ArrayList<File>();
        File[] files = dir.listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.getName().endsWith(".mp3")) out.add(f);
            }
        }
        return out;
    }
}
