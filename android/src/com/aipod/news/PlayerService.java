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
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.PlaybackParams;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Binder;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;

import java.io.File;
import java.io.FileInputStream;
import java.util.ArrayList;
import java.util.List;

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

    private final IBinder binder = new LocalBinder();
    private final List<Listener> listeners = new ArrayList<Listener>();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final List<Episode> playlist = new ArrayList<Episode>();

    private MediaPlayer mp;
    private FileInputStream audioStream;
    private List<String> streamUrls;
    private int streamUrlIdx = 0;
    private MediaSession session;
    private ProgressStore progress;
    private AudioManager audioManager;
    private State state = State.IDLE;
    private int index = -1;
    private float speed = 1.0f;
    private boolean resumeOnFocus = false;
    private boolean foregroundStarted = false;
    private String lastError = "";
    private boolean noisyRegistered = false;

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

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            savePosition();
            if (state == State.PLAYING) {
                handler.postDelayed(this, 5000);
            }
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        progress = new ProgressStore(this);
        audioManager = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        speed = Config.speed(this);
        createChannel();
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
        handler.removeCallbacks(ticker);
        savePosition();
        releasePlayer();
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
        String text = state == State.PREPARING ? "准备中" : (cur != null ? cur.slotLabel() : "");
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

    private void log(String msg) {
        lastError = msg;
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

    private void releasePlayer() {
        if (audioStream != null) {
            try {
                audioStream.close();
            } catch (Exception ignored) {
            }
            audioStream = null;
        }
        if (mp != null) {
            try {
                mp.reset();
                mp.release();
            } catch (Exception ignored) {
            }
            mp = null;
        }
    }

    private void savePosition() {
        Episode cur = getCurrent();
        if (cur == null || mp == null) return;
        try {
            int pos = mp.getCurrentPosition();
            if (pos > 0) progress.setPosition(cur.id, pos);
        } catch (Exception ignored) {
        }
    }

    private void applySpeed() {
        if (mp == null || Build.VERSION.SDK_INT < 23) return;
        if (Math.abs(speed - 1.0f) < 0.001f) return;
        try {
            PlaybackParams params = mp.getPlaybackParams();
            params.setSpeed(speed);
            mp.setPlaybackParams(params);
        } catch (Exception e) {
            lastError = "倍速设置失败: " + e.getMessage();
        }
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
        streamUrls = null;
        streamUrlIdx = 0;
        startPlay(ep, idx, f, null);
    }

    public void playEpisodeStream(Episode ep, int idx, List<String> urls) {
        if (ep == null || urls == null || urls.isEmpty()) return;
        streamUrls = new ArrayList<String>(urls);
        streamUrlIdx = 0;
        startPlay(ep, idx, null, streamUrls.get(0));
    }

    private void startPlay(Episode ep, int idx, final File localFile, final String streamUrl) {
        if (localFile != null) {
            if (!localFile.exists() || localFile.length() == 0) {
                releasePlayer();
                lastError = "音频文件不存在: " + localFile.getAbsolutePath();
                state = State.ERROR;
                ensureForeground();
                notifyListeners();
                return;
            }
        } else if (streamUrl == null) {
            return;
        }
        savePosition();
        releasePlayer();
        handler.removeCallbacks(ticker);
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
        lastError = "";
        state = State.PREPARING;
        requestFocus();
        if (session != null) session.setActive(true);
        ensureForeground();
        updateSession();
        notifyListeners();
        try {
            final MediaPlayer player = new MediaPlayer();
            mp = player;
            player.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build());
            player.setWakeMode(getApplicationContext(), PowerManager.PARTIAL_WAKE_LOCK);
            if (localFile != null) {
                // Pass a file descriptor opened in our own process: system mediaserver
                // cannot always open app-private paths on Android 10+ (scoped storage).
                try {
                    audioStream = new FileInputStream(localFile);
                    player.setDataSource(audioStream.getFD());
                } catch (Exception fdErr) {
                    log("FD 数据源失败，改用路径: " + fdErr);
                    player.setDataSource(localFile.getAbsolutePath());
                }
            } else {
                player.setDataSource(streamUrl);
            }
            player.setOnPreparedListener(new MediaPlayer.OnPreparedListener() {
                @Override
                public void onPrepared(MediaPlayer m) {
                    if (m != mp) return;
                    try {
                        lastError = "";
                        int dur = m.getDuration();
                        long pos = progress.getPosition(ep.id);
                        if (pos > 1000 && pos < dur - 3000) {
                            m.seekTo((int) pos);
                        }
                        m.start();
                        applySpeed();
                        state = State.PLAYING;
                        handler.removeCallbacks(ticker);
                        handler.postDelayed(ticker, 5000);
                        ensureForeground();
                        updateSession();
                        notifyListeners();
                    } catch (Exception e) {
                        lastError = "开播失败: " + e.getClass().getSimpleName() + " " + e.getMessage();
                        state = State.ERROR;
                        ensureForeground();
                        notifyListeners();
                    }
                }
            });
            player.setOnCompletionListener(new MediaPlayer.OnCompletionListener() {
                @Override
                public void onCompletion(MediaPlayer m) {
                    if (m != mp) return;
                    progress.setPosition(ep.id, m.getDuration());
                    handler.removeCallbacks(ticker);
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
            player.setOnErrorListener(new MediaPlayer.OnErrorListener() {
                @Override
                public boolean onError(MediaPlayer m, int what, int extra) {
                    if (m != mp) return true;
                    lastError = streamUrl != null
                            ? ("流媒体错误 what=" + what + " extra=" + extra + " url=" + streamUrl)
                            : ("播放器错误 what=" + what + " extra=" + extra + " size=" + localFile.length());
                    releasePlayer();
                    if (streamUrl != null && streamUrls != null && streamUrlIdx + 1 < streamUrls.size()) {
                        streamUrlIdx++;
                        final String next = streamUrls.get(streamUrlIdx);
                        handler.post(new Runnable() {
                            @Override
                            public void run() {
                                startPlay(ep, index, null, next);
                            }
                        });
                        return true;
                    }
                    state = State.ERROR;
                    ensureForeground();
                    updateSession();
                    notifyListeners();
                    return true;
                }
            });
            player.prepareAsync();
        } catch (Exception e) {
            lastError = "创建播放器失败: " + e.getClass().getSimpleName() + " " + e.getMessage();
            releasePlayer();
            state = State.ERROR;
            ensureForeground();
            updateSession();
            notifyListeners();
        }
    }

    public void pause() {
        if (mp != null && state == State.PLAYING) {
            savePosition();
            try {
                mp.pause();
            } catch (Exception ignored) {
            }
            state = State.PAUSED;
            handler.removeCallbacks(ticker);
            abandonFocus();
            ensureForeground();
            updateSession();
            notifyListeners();
        }
    }

    public void resume() {
        if (state == State.PAUSED && mp != null) {
            requestFocus();
            try {
                mp.start();
                applySpeed();
                state = State.PLAYING;
                handler.removeCallbacks(ticker);
                handler.postDelayed(ticker, 5000);
                ensureForeground();
                updateSession();
                notifyListeners();
            } catch (Exception e) {
                state = State.ERROR;
                notifyListeners();
            }
        } else if (state == State.ENDED || state == State.ERROR) {
            Episode cur = getCurrent();
            if (cur != null) {
                progress.clear(cur.id);
                playEpisode(cur, index);
            } else if (!playlist.isEmpty()) {
                progress.clear(playlist.get(0).id);
                playEpisode(playlist.get(0), 0);
            }
        } else if (state == State.IDLE && !playlist.isEmpty()) {
            playEpisode(playlist.get(0), 0);
        }
    }

    public void toggle() {
        if (state == State.PLAYING) pause();
        else resume();
    }

    public void seekTo(int ms) {
        if (mp == null) return;
        try {
            int dur = mp.getDuration();
            int pos = Math.max(0, dur > 0 ? Math.min(ms, dur) : ms);
            mp.seekTo(pos);
            Episode cur = getCurrent();
            if (cur != null) progress.setPosition(cur.id, pos);
            updateSession();
            notifyListeners();
        } catch (Exception ignored) {
        }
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
        if (state == State.PLAYING) applySpeed();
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
        if (mp != null) {
            try {
                return mp.getCurrentPosition();
            } catch (Exception ignored) {
            }
        }
        Episode cur = getCurrent();
        return cur != null ? progress.getPosition(cur.id) : 0L;
    }

    public long getDuration() {
        if (mp != null) {
            try {
                int d = mp.getDuration();
                if (d > 0) return d;
            } catch (Exception ignored) {
            }
        }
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
