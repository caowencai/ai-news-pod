package com.aipod.news;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Binder;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.view.View;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

/**
 * Playback is done by an HTML5 <audio> element inside a hidden WebView: the
 * chromium WebView media stack is far more compatible across car head units
 * than the device's system MediaPlayer (which returns vendor errors like -38
 * on some units). We keep MediaSession / notification / audio focus ourselves.
 */
public class PlayerService extends Service {
    public enum State { IDLE, PREPARING, PLAYING, PAUSED, ENDED, ERROR }

    public interface Listener {
        void onStateChanged();
    }

    public class LocalBinder extends Binder {
        public PlayerService getService() {
            return PlayerService.this;
        }
    }

    public static final String ACTION_TOGGLE = "com.aipod.news.TOGGLE";
    public static final String ACTION_NEXT = "com.aipod.news.NEXT";
    public static final String ACTION_PREV = "com.aipod.news.PREV";
    private static final int NOTIF_ID = 1;
    private static final String CHANNEL_ID = "playback";

    private static final String PLAYER_HTML =
            "<!doctype html><html><head><meta charset='utf-8'><style>body{margin:0}</style></head><body>"
            + "<audio id='a' preload='auto'></audio><script>"
            + "var a=document.getElementById('a');var started=false;"
            + "function post(){try{AndroidBridge.onTime(a.currentTime*1000,(a.duration&&isFinite(a.duration))?a.duration*1000:0);}catch(e){}}"
            + "a.addEventListener('loadedmetadata',function(){try{AndroidBridge.onMeta(a.duration*1000);}catch(e){}});"
            + "a.addEventListener('timeupdate',post);"
            + "a.addEventListener('playing',function(){try{AndroidBridge.onPlaying();}catch(e){}});"
            + "a.addEventListener('waiting',function(){try{AndroidBridge.onBuffering();}catch(e){}});"
            + "a.addEventListener('ended',function(){try{AndroidBridge.onEnded();}catch(e){}});"
            + "a.addEventListener('error',function(){var e=a.error;try{AndroidBridge.onErr(e?('code '+e.code+' '+(e.message||'')):'unknown');}catch(x){}});"
            + "window.playAudio=function(url,posSec,rate){started=false;a.pause();a.src=url;a.playbackRate=rate;"
            + "var go=function(){if(started)return;started=true;try{if(posSec>0)a.currentTime=posSec;}catch(e){}"
            + "a.play().then(function(){try{AndroidBridge.onPlaying();}catch(e){}}).catch(function(err){try{AndroidBridge.onErr('play: '+err);}catch(e){}});};"
            + "if(a.readyState>=1){go();}else{a.addEventListener('loadedmetadata',go,{once:true});}};"
            + "window.pauseAudio=function(){a.pause();};"
            + "window.resumeAudio=function(){a.play().then(function(){try{AndroidBridge.onPlaying();}catch(e){}}).catch(function(err){try{AndroidBridge.onErr('resume: '+err);}catch(e){}});};"
            + "window.seekAudio=function(sec){try{a.currentTime=sec;}catch(e){}};"
            + "window.setRate=function(r){try{a.playbackRate=r;}catch(e){}};"
            + "</script></body></html>";

    private final IBinder binder = new LocalBinder();
    private final List<Listener> listeners = new ArrayList<Listener>();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final List<Episode> playlist = new ArrayList<Episode>();

    private WebView web;
    private MediaSession session;
    private ProgressStore progress;
    private AudioManager audioManager;
    private State state = State.IDLE;
    private int index = -1;
    private float speed = 1.0f;
    private long jsPosition = 0;
    private long jsDuration = 0;
    private long lastSave = 0;
    private boolean resumeOnFocus = false;
    private boolean foregroundStarted = false;
    private boolean noisyRegistered = false;
    private String lastError = "";
    private String currentUrl = null;
    private List<String> streamUrls = null;
    private int streamUrlIdx = 0;

    private final AudioManager.OnAudioFocusChangeListener focusListener =
            new AudioManager.OnAudioFocusChangeListener() {
                @Override
                public void onAudioFocusChange(int focusChange) {
                    if (focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                            || focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
                        if (state == State.PLAYING) {
                            resumeOnFocus = true;
                            pause();
                        }
                    } else if (focusChange == AudioManager.AUDIOFOCUS_LOSS) {
                        resumeOnFocus = false;
                        if (state == State.PLAYING) pause();
                    } else if (focusChange == AudioManager.AUDIOFOCUS_GAIN) {
                        if (resumeOnFocus && state == State.PAUSED) {
                            resumeOnFocus = false;
                            resume();
                        }
                    }
                }
            };

    private final BroadcastReceiver noisyReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(intent.getAction())) {
                resumeOnFocus = false;
                if (state == State.PLAYING) pause();
            }
        }
    };

    private class Bridge {
        @JavascriptInterface
        public void onTime(final double posMs, final double durMs) {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    jsPosition = (long) Math.max(0, posMs);
                    if (durMs > 0 && !Double.isInfinite(durMs)) jsDuration = (long) durMs;
                    long now = System.currentTimeMillis();
                    if (now - lastSave > 3000) {
                        lastSave = now;
                        savePosition();
                    }
                }
            });
        }

        @JavascriptInterface
        public void onMeta(final double durMs) {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    if (durMs > 0 && !Double.isInfinite(durMs)) jsDuration = (long) durMs;
                    updateSession();
                }
            });
        }

        @JavascriptInterface
        public void onPlaying() {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    lastError = "";
                    if (state != State.PLAYING) {
                        state = State.PLAYING;
                        ensureForeground();
                        updateSession();
                        notifyListeners();
                    }
                }
            });
        }

        @JavascriptInterface
        public void onBuffering() {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    if (state == State.PLAYING) {
                        state = State.PREPARING;
                        updateSession();
                        notifyListeners();
                    }
                }
            });
        }

        @JavascriptInterface
        public void onEnded() {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    Episode cur = getCurrent();
                    if (cur != null) progress.setPosition(cur.id, jsDuration > 0 ? jsDuration : cur.durationSec * 1000L);
                    if (index + 1 < playlist.size()) {
                        Episode next = playlist.get(index + 1);
                        File nf = FeedStore.audioFile(PlayerService.this, next.id);
                        if (nf.exists() && nf.length() > 0) {
                            playEpisode(next, index + 1);
                            return;
                        }
                    }
                    state = State.ENDED;
                    ensureForeground();
                    updateSession();
                    notifyListeners();
                }
            });
        }

        @JavascriptInterface
        public void onErr(final String msg) {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    lastError = (currentUrl != null && currentUrl.startsWith("http") ? "流媒体错误: " : "播放器错误: ")
                            + msg + (currentUrl != null ? " url=" + currentUrl : "");
                    if (streamUrls != null && streamUrlIdx + 1 < streamUrls.size()) {
                        streamUrlIdx++;
                        String next = streamUrls.get(streamUrlIdx);
                        Episode cur = getCurrent();
                        if (cur != null) {
                            startPlay(cur, index, next);
                            return;
                        }
                    }
                    state = State.ERROR;
                    ensureForeground();
                    updateSession();
                    notifyListeners();
                }
            });
        }
    }

    private void js(final String code) {
        if (web == null) return;
        web.post(new Runnable() {
            @Override
            public void run() {
                try {
                    web.evaluateJavascript(code, null);
                } catch (Exception ignored) {
                }
            }
        });
    }

    private static String jsStr(String s) {
        return "'" + (s == null ? "" : s.replace("\\", "\\\\").replace("'", "\\'")) + "'";
    }

    @Override
    public void onCreate() {
        super.onCreate();
        progress = new ProgressStore(this);
        audioManager = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        speed = Config.speed(this);
        createChannel();

        web = new WebView(getApplicationContext());
        web.setVisibility(View.GONE);
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setAllowFileAccess(true);
        ws.setAllowFileAccessFromFileURLs(true);
        ws.setAllowUniversalAccessFromFileURLs(true);
        if (Build.VERSION.SDK_INT >= 21) {
            ws.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        }
        web.setWebChromeClient(new WebChromeClient());
        web.addJavascriptInterface(new Bridge(), "AndroidBridge");
        web.loadDataWithBaseURL("https://caowencai.github.io/", PLAYER_HTML, "text/html", "utf-8", null);

        session = new MediaSession(this, "AIPod");
        session.setCallback(new MediaSession.Callback() {
            @Override
            public void onPlay() {
                resume();
            }

            @Override
            public void onPause() {
                pause();
            }

            @Override
            public void onStop() {
                pause();
            }

            @Override
            public void onSkipToNext() {
                playNext();
            }

            @Override
            public void onSkipToPrevious() {
                playPrev();
            }

            @Override
            public void onSeekTo(long pos) {
                seekTo((int) pos);
            }
        });
        session.setActive(true);
        registerReceiver(noisyReceiver, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        noisyRegistered = true;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return binder;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        ensureForeground();
        String action = intent != null ? intent.getAction() : null;
        if (ACTION_TOGGLE.equals(action)) toggle();
        else if (ACTION_NEXT.equals(action)) playNext();
        else if (ACTION_PREV.equals(action)) playPrev();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        savePosition();
        js("pauseAudio()");
        if (noisyRegistered) {
            try {
                unregisterReceiver(noisyReceiver);
            } catch (Exception ignored) {
            }
            noisyRegistered = false;
        }
        if (session != null) {
            session.setActive(false);
            session.release();
        }
        if (web != null) {
            try {
                web.destroy();
            } catch (Exception ignored) {
            }
            web = null;
        }
        super.onDestroy();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null && nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL_ID, "播放", NotificationManager.IMPORTANCE_LOW);
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
        }
    }

    private int piFlags() {
        int f = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) f |= PendingIntent.FLAG_IMMUTABLE;
        return f;
    }

    private PendingIntent servicePI(String action, int req) {
        Intent i = new Intent(this, PlayerService.class).setAction(action);
        return PendingIntent.getService(this, req, i, piFlags());
    }

    private Notification buildNotification() {
        Episode cur = getCurrent();
        String title = cur != null ? cur.title : getString(R.string.show_title);
        String text = state == State.PREPARING ? "缓冲中" : (cur != null ? cur.slotLabel() : "");
        boolean playing = state == State.PLAYING;

        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            b = new Notification.Builder(this, CHANNEL_ID);
        } else {
            b = new Notification.Builder(this);
        }
        b.setSmallIcon(android.R.drawable.ic_media_play)
                .setContentTitle(title)
                .setContentText(text)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .addAction(android.R.drawable.ic_media_previous, "上一集", servicePI(ACTION_PREV, 1))
                .addAction(playing ? android.R.drawable.ic_media_pause : android.R.drawable.ic_media_play,
                        playing ? "暂停" : "播放", servicePI(ACTION_TOGGLE, 2))
                .addAction(android.R.drawable.ic_media_next, "下一集", servicePI(ACTION_NEXT, 3));
        if (session != null) {
            b.setStyle(new Notification.MediaStyle().setMediaSession(session.getSessionToken())
                    .setShowActionsInCompactView(0, 1, 2));
        }
        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        b.setContentIntent(PendingIntent.getActivity(this, 0, open, piFlags()));
        return b.build();
    }

    public String getLastError() {
        return lastError;
    }

    private void ensureForeground() {
        try {
            Notification n = buildNotification();
            if (!foregroundStarted) {
                startForeground(NOTIF_ID, n);
                foregroundStarted = true;
            } else {
                NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
                if (nm != null) nm.notify(NOTIF_ID, n);
            }
        } catch (Exception e) {
            lastError = "通知服务失败: " + e.getClass().getSimpleName() + " " + e.getMessage();
        }
    }

    private void notifyListeners() {
        for (Listener l : new ArrayList<Listener>(listeners)) {
            l.onStateChanged();
        }
    }

    private void updateSession() {
        if (session == null) return;
        int pbState;
        switch (state) {
            case PLAYING: pbState = PlaybackState.STATE_PLAYING; break;
            case PAUSED: pbState = PlaybackState.STATE_PAUSED; break;
            case PREPARING: pbState = PlaybackState.STATE_BUFFERING; break;
            case ENDED: pbState = PlaybackState.STATE_STOPPED; break;
            case ERROR: pbState = PlaybackState.STATE_ERROR; break;
            default: pbState = PlaybackState.STATE_NONE;
        }
        long actions = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_SKIP_TO_NEXT
                | PlaybackState.ACTION_SKIP_TO_PREVIOUS | PlaybackState.ACTION_SEEK_TO
                | PlaybackState.ACTION_STOP;
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(actions)
                .setState(pbState, getPosition(), speed)
                .build());
        Episode cur = getCurrent();
        if (cur != null) {
            session.setMetadata(new MediaMetadata.Builder()
                    .putString(MediaMetadata.METADATA_KEY_TITLE, cur.title)
                    .putString(MediaMetadata.METADATA_KEY_ARTIST, getString(R.string.show_title))
                    .putString(MediaMetadata.METADATA_KEY_ALBUM, getString(R.string.show_title))
                    .putLong(MediaMetadata.METADATA_KEY_DURATION, getDuration())
                    .build());
        }
    }

    private boolean requestFocus() {
        if (audioManager == null) return false;
        int r = audioManager.requestAudioFocus(focusListener, AudioManager.STREAM_MUSIC,
                AudioManager.AUDIOFOCUS_GAIN);
        return r == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
    }

    private void abandonFocus() {
        if (audioManager != null) audioManager.abandonAudioFocus(focusListener);
    }

    private void savePosition() {
        Episode cur = getCurrent();
        if (cur == null) return;
        if (jsPosition > 0) progress.setPosition(cur.id, jsPosition);
    }

    public void setPlaylist(List<Episode> eps) {
        playlist.clear();
        if (eps != null) playlist.addAll(eps);
        Episode cur = getCurrent();
        if (cur != null) {
            for (int i = 0; i < playlist.size(); i++) {
                if (playlist.get(i).id.equals(cur.id)) {
                    index = i;
                    break;
                }
            }
        }
    }

    public void playEpisode(Episode ep, int idx) {
        if (ep == null) return;
        File f = FeedStore.audioFile(this, ep.id);
        if (!f.exists() || f.length() == 0) {
            lastError = "音频文件不存在: " + f.getAbsolutePath();
            state = State.ERROR;
            ensureForeground();
            notifyListeners();
            return;
        }
        streamUrls = null;
        streamUrlIdx = 0;
        startPlay(ep, idx, "file://" + f.getAbsolutePath());
    }

    public void playEpisodeStream(Episode ep, int idx, List<String> urls) {
        if (ep == null || urls == null || urls.isEmpty()) {
            lastError = "没有可用的音频地址";
            state = State.ERROR;
            notifyListeners();
            return;
        }
        streamUrls = new ArrayList<String>(urls);
        streamUrlIdx = 0;
        startPlay(ep, idx, streamUrls.get(0));
    }

    private void startPlay(Episode ep, int idx, String url) {
        if (ep == null || url == null) return;
        savePosition();
        if (playlist.isEmpty() || idx < 0 || idx >= playlist.size()
                || !playlist.get(idx).id.equals(ep.id)) {
            boolean found = false;
            for (int i = 0; i < playlist.size(); i++) {
                if (playlist.get(i).id.equals(ep.id)) {
                    idx = i;
                    found = true;
                    break;
                }
            }
            if (!found) {
                playlist.add(0, ep);
                idx = 0;
            }
        }
        index = idx;
        currentUrl = url;
        lastError = "";
        jsPosition = 0;
        jsDuration = 0;
        state = State.PREPARING;
        requestFocus();
        if (session != null) session.setActive(true);
        ensureForeground();
        updateSession();
        notifyListeners();

        long pos = progress.getPosition(ep.id);
        long durMs = ep.durationSec * 1000L;
        if (durMs > 0 && pos >= durMs * 95 / 100) pos = 0;
        jsPosition = pos;
        js("playAudio(" + jsStr(url) + "," + (pos / 1000.0) + "," + speed + ")");
    }

    public void pause() {
        if (state == State.PLAYING || state == State.PREPARING) {
            savePosition();
            js("pauseAudio()");
            state = State.PAUSED;
            abandonFocus();
            ensureForeground();
            updateSession();
            notifyListeners();
        }
    }

    public void resume() {
        if (state == State.PAUSED) {
            requestFocus();
            state = State.PLAYING;
            js("resumeAudio()");
            ensureForeground();
            updateSession();
            notifyListeners();
        } else if (state == State.ENDED || state == State.ERROR) {
            Episode cur = getCurrent();
            if (cur != null) {
                progress.clear(cur.id);
                if (streamUrls != null && !streamUrls.isEmpty()) {
                    streamUrlIdx = 0;
                    startPlay(cur, index, streamUrls.get(0));
                } else {
                    playEpisode(cur, index);
                }
            } else if (!playlist.isEmpty()) {
                progress.clear(playlist.get(0).id);
                playEpisode(playlist.get(0), 0);
            }
        } else if (state == State.IDLE && !playlist.isEmpty()) {
            playEpisode(playlist.get(0), 0);
        }
    }

    public void toggle() {
        if (state == State.PLAYING || state == State.PREPARING) pause();
        else resume();
    }

    public void seekTo(int ms) {
        Episode cur = getCurrent();
        if (cur == null) return;
        int pos = Math.max(0, ms);
        jsPosition = pos;
        progress.setPosition(cur.id, pos);
        js("seekAudio(" + (pos / 1000.0) + ")");
        updateSession();
        notifyListeners();
    }

    public void skipBy(long deltaMs) {
        seekTo((int) (getPosition() + deltaMs));
    }

    public void playNext() {
        if (index + 1 < playlist.size()) {
            Episode next = playlist.get(index + 1);
            File f = FeedStore.audioFile(this, next.id);
            if (f.exists() && f.length() > 0) playEpisode(next, index + 1);
        }
    }

    public void playPrev() {
        if (index > 0) {
            Episode prev = playlist.get(index - 1);
            File f = FeedStore.audioFile(this, prev.id);
            if (f.exists() && f.length() > 0) playEpisode(prev, index - 1);
        }
    }

    public void setSpeed(float s) {
        speed = s;
        js("setRate(" + s + ")");
        updateSession();
    }

    public State getState() {
        return state;
    }

    public Episode getCurrent() {
        if (index >= 0 && index < playlist.size()) return playlist.get(index);
        return null;
    }

    public int getIndex() {
        return index;
    }

    public long getPosition() {
        return jsPosition;
    }

    public long getDuration() {
        if (jsDuration > 0) return jsDuration;
        Episode cur = getCurrent();
        return cur != null ? cur.durationSec * 1000L : 0L;
    }

    public void addListener(Listener l) {
        if (l != null && !listeners.contains(l)) listeners.add(l);
    }

    public void removeListener(Listener l) {
        listeners.remove(l);
    }
}
