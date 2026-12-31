package com.aipod.news;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;

public class Downloader {
    public static volatile String lastError = "";

    public interface Listener {
        void onProgress(int percent);
    }

    public static boolean download(String url, File target, Listener listener) {
        lastError = "";
        if (target.exists() && target.length() > 0) return true;
        File dir = target.getParentFile();
        if (dir != null && !dir.exists()) dir.mkdirs();
        File part = new File(target.getPath() + ".part");

        for (int attempt = 0; attempt < 3; attempt++) {
            HttpURLConnection c = null;
            try {
                long existing = part.exists() ? part.length() : 0;
                c = Http.open(url, 15000, 30000);
                if (existing > 0) c.setRequestProperty("Range", "bytes=" + existing + "-");
                int code = c.getResponseCode();
                boolean append;
                if (code == 206 && existing > 0) {
                    append = true;
                } else if (code == 200) {
                    append = false;
                    existing = 0;
                } else {
                    lastError = "HTTP " + code;
                    throw new IOException("HTTP " + code);
                }
                long total = c.getContentLengthLong();
                if (total > 0) total += existing;
                InputStream in = c.getInputStream();
                FileOutputStream out = new FileOutputStream(part, append);
                byte[] buf = new byte[16384];
                long downloaded = existing;
                int n;
                int lastPct = -1;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    downloaded += n;
                    if (total > 0 && listener != null) {
                        int pct = (int) Math.min(100, downloaded * 100 / total);
                        if (pct != lastPct) {
                            lastPct = pct;
                            listener.onProgress(pct);
                        }
                    }
                }
                out.close();
                in.close();
                if (total > 0 && part.length() < total) {
                    throw new IOException("incomplete download");
                }
                if (target.exists()) target.delete();
                if (!part.renameTo(target)) throw new IOException("rename failed");
                if (listener != null) listener.onProgress(100);
                return true;
            } catch (Exception e) {
                lastError = e.getClass().getSimpleName() + ": " + e.getMessage();
                if (attempt < 2) {
                    try {
                        Thread.sleep(1000L * (attempt + 1));
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        return false;
                    }
                }
            } finally {
                if (c != null) c.disconnect();
            }
        }
        return false;
    }
}
