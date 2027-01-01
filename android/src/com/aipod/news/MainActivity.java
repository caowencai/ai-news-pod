package com.aipod.news;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ComponentName;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.text.InputType;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity implements PlayerService.Listener {
    private static final long AUTO_REFRESH_MS = 30L * 60L * 1000L;

    private FeedStore store;
    private List<Episode> episodes = new ArrayList<Episode>();
    private ProgressStore progress;
    private PlayerService service;
    private boolean bound = false;
    private boolean serviceStarted = false;
    private boolean refreshing = false;
    private boolean downloading = false;
    private String downloadingId = null;
    private boolean userSeeking = false;
    private Episode pendingPlay = null;
    private int pendingIndex = 0;
    private List<String> pendingUrls = null;

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());

    private TextView tvStatus, tvLatestTitle, tvLatestMeta, tvTime, tvListHeader, tvDebug;
    private Button btnPlay, btnToggle, btnPrev, btnNext, btnRewind, btnForward, btnRefresh, btnSettings;
    private SeekBar seekBar;
    private LinearLayout listContainer;

    private final ServiceConnection conn = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            service = ((PlayerService.LocalBinder) binder).getService();
            bound = true;
            service.addListener(MainActivity.this);
            service.setPlaylist(episodes);
            service.setSpeed(Config.speed(MainActivity.this));
            if (pendingPlay != null) {
                Episode ep = pendingPlay;
                int idx = pendingIndex;
                List<String> urls = pendingUrls;
                pendingPlay = null;
                pendingUrls = null;
                service.setPlaylist(episodes);
                if (urls != null && !urls.isEmpty()) service.playEpisodeStream(ep, idx, urls);
                else service.playEpisode(ep, idx);
            }
            renderList();
            updateUi();
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            service = null;
            bound = false;
        }
    };

    private final Runnable uiTick = new Runnable() {
        @Override
        public void run() {
            updateUi();
            ui.postDelayed(this, 500);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        progress = new ProgressStore(this);
        store = new FeedStore(this, Config.sources(this));

        tvStatus = findViewById(R.id.tvStatus);
        tvLatestTitle = findViewById(R.id.tvLatestTitle);
        tvLatestMeta = findViewById(R.id.tvLatestMeta);
        tvTime = findViewById(R.id.tvTime);
        tvListHeader = findViewById(R.id.tvListHeader);
        tvDebug = findViewById(R.id.tvDebug);
        btnPlay = findViewById(R.id.btnPlay);
        btnToggle = findViewById(R.id.btnToggle);
        btnPrev = findViewById(R.id.btnPrev);
        btnNext = findViewById(R.id.btnNext);
        btnRewind = findViewById(R.id.btnRewind);
        btnForward = findViewById(R.id.btnForward);
        btnRefresh = findViewById(R.id.btnRefresh);
        btnSettings = findViewById(R.id.btnSettings);
        seekBar = findViewById(R.id.seekBar);
        listContainer = findViewById(R.id.listContainer);

        episodes = store.loadCached();
        tvStatus.setText("本地缓存 " + episodes.size() + " 集 · 来源：" + store.lastSource());

        btnPlay.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                onBigPlay();
            }
        });
        btnToggle.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                onToggle();
            }
        });
        btnPrev.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (service != null) service.playPrev();
            }
        });
        btnNext.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (service != null) service.playNext();
            }
        });
        btnRewind.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (service != null) service.skipBy(-15000);
            }
        });
        btnForward.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (service != null) service.skipBy(30000);
            }
        });
        btnRefresh.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                refresh();
            }
        });
        btnSettings.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showSettings();
            }
        });
        seekBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
                userSeeking = true;
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
                userSeeking = false;
                if (service != null) {
                    long dur = service.getDuration();
                    if (dur > 0) service.seekTo((int) (dur * sb.getProgress() / 1000L));
                }
            }
        });
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
                ui.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1);
                        } catch (Exception ignored) {
                        }
                    }
                }, 1500);
            }
        }

        Intent svc = new Intent(this, PlayerService.class);
        bound = bindService(svc, conn, Context.BIND_AUTO_CREATE);

        renderLatest();
        renderList();
        updateUi();

        if (episodes.isEmpty() || System.currentTimeMillis() - Config.lastRefresh(this) > AUTO_REFRESH_MS) {
            refresh();
        }
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacks(uiTick);
        if (bound) {
            try {
                if (service != null) service.removeListener(this);
                unbindService(conn);
            } catch (Exception ignored) {
            }
            bound = false;
        }
        io.shutdownNow();
        super.onDestroy();
    }

    @Override
    public void onStateChanged() {
        ui.post(new Runnable() {
            @Override
            public void run() {
                renderList();
                updateUi();
                if (service != null && service.getState() == PlayerService.State.ENDED) {
                    int next = service.getIndex() + 1;
                    if (next < episodes.size()) {
                        playEpisode(episodes.get(next), next);
                    }
                }
            }
        });
    }

    private void ensureServiceStarted() {
        if (serviceStarted) return;
        serviceStarted = true;
        Intent svc = new Intent(this, PlayerService.class);
        try {
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
            else startService(svc);
        } catch (Exception ignored) {
        }
    }

    private boolean isLatest(Episode ep) {
        return ep != null && !episodes.isEmpty() && episodes.get(0).id.equals(ep.id);
    }

    private void onBigPlay() {
        if (episodes.isEmpty()) {
            refresh();
            return;
        }
        Episode latest = episodes.get(0);
        if (service != null && service.getCurrent() != null
                && service.getCurrent().id.equals(latest.id)) {
            PlayerService.State st = service.getState();
            if (st == PlayerService.State.PLAYING) {
                service.pause();
                return;
            }
            if (st == PlayerService.State.PAUSED) {
                service.resume();
                return;
            }
            if (st == PlayerService.State.PREPARING) return;
        }
        playEpisode(latest, 0);
    }

    private void onToggle() {
        if (service != null && service.getCurrent() != null) {
            service.toggle();
        } else if (!episodes.isEmpty()) {
            playEpisode(episodes.get(0), 0);
        }
    }

    private void playEpisode(Episode ep, int idx) {
        if (ep == null) return;
        File f = FeedStore.audioFile(this, ep.id);
        if (f.exists() && f.length() > 0 && ep.size > 0) {
            long len = f.length();
            boolean sizeOk = Math.abs(len - ep.size) <= Math.max(300000L, ep.size / 50);
            if (!sizeOk) {
                f.delete(); // stale/corrupt cached copy from an earlier version
            }
        }
        if (f.exists() && f.length() > 0) {
            ensureServiceStarted();
            if (service != null) {
                service.setPlaylist(episodes);
                service.playEpisode(ep, idx);
            } else {
                pendingPlay = ep;
                pendingIndex = idx;
                pendingUrls = null;
            }
            return;
        }
        // No local file: stream directly from the best mirror (instant start, no 16MB wait)
        ensureServiceStarted();
        tvStatus.setText("正在连接音频源…");
        final Episode fep = ep;
        final int fidx = idx;
        io.execute(new Runnable() {
            @Override
            public void run() {
                final List<String> urls = store.streamUrls(fep);
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        if (service != null) {
                            service.setPlaylist(episodes);
                            service.playEpisodeStream(fep, fidx, urls);
                        } else {
                            pendingPlay = fep;
                            pendingIndex = fidx;
                            pendingUrls = urls;
                        }
                    }
                });
            }
        });
    }

    private void startDownload(final Episode ep, final int idx, final boolean playAfter) {
        if (downloading) {
            toast("正在下载其他节目，请稍候");
            return;
        }
        downloading = true;
        downloadingId = ep.id;
        final List<String> urls = store.audioCandidates(ep.audio);
        final File target = FeedStore.audioFile(this, ep.id);
        tvStatus.setText("正在下载：" + ep.title + " 0%");
        io.execute(new Runnable() {
            @Override
            public void run() {
                boolean ok = false;
                String lastErr = "";
                String usedFrom = "";
                File alt = new File(target.getPath() + ".alt");
                if (alt.exists()) alt.delete();
                int idxUrl = 0;
                for (String url : urls) {
                    idxUrl++;
                    if (ok) break;
                    boolean got = Downloader.download(url, target, new Downloader.Listener() {
                        @Override
                        public void onProgress(final int percent) {
                            ui.post(new Runnable() {
                                @Override
                                public void run() {
                                    if (ep.id.equals(downloadingId)) {
                                        tvStatus.setText("正在下载：" + ep.title + " " + percent + "%");
                                    }
                                }
                            });
                        }
                    });
                    if (!got) {
                        lastErr = Downloader.lastError;
                        continue;
                    }
                    long len = target.length();
                    boolean sizeOk = ep.size <= 0
                            || Math.abs(len - ep.size) <= Math.max(300000L, ep.size / 50);
                    if (sizeOk) {
                        ok = true;
                        usedFrom = url;
                        break;
                    }
                    // Cached mirror may serve an older version with the same path;
                    // keep it as a fallback and try the next source for a size match.
                    if (!alt.exists()) {
                        target.renameTo(alt);
                    } else {
                        target.delete();
                    }
                    lastErr = "文件大小不符 " + len + "/" + ep.size;
                }
                if (!ok && alt.exists()) {
                    target.delete();
                    alt.renameTo(target);
                    ok = true;
                    usedFrom = urls.isEmpty() ? "" : urls.get(0) + " (大小不符，使用备用镜像文件)";
                } else if (ok && alt.exists()) {
                    alt.delete();
                }
                final boolean success = ok;
                final String errText = lastErr;
                final String srcText = usedFrom;
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        downloading = false;
                        downloadingId = null;
                        if (success) {
                            tvStatus.setText("下载完成 · 来源：" + srcText);
                            if (playAfter) {
                                playEpisode(ep, idx);
                            } else {
                                renderList();
                                updateUi();
                            }
                        } else {
                            tvStatus.setText("下载失败：" + errText + "（点击播放重试）");
                            toast("下载失败");
                        }
                    }
                });
            }
        });
    }

    private void refresh() {
        if (refreshing) return;
        refreshing = true;
        tvStatus.setText("正在刷新…");
        final Context app = this;
        io.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    final List<Episode> eps = store.refresh();
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            refreshing = false;
                            episodes = eps;
                            Config.setLastRefresh(app, System.currentTimeMillis());
                            tvStatus.setText("已更新 " + eps.size() + " 集 · 来源：" + store.lastSource());
                            if (service != null) service.setPlaylist(episodes);
                            renderLatest();
                            renderList();
                            updateUi();
                            maybeAutoDownloadLatest();
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            refreshing = false;
                            tvStatus.setText("刷新失败（显示本地缓存）：" + e.getMessage());
                            renderList();
                        }
                    });
                }
            }
        });
    }

    private void maybeAutoDownloadLatest() {
        if (!Config.autoDownload(this) || episodes.isEmpty() || downloading) return;
        Episode latest = episodes.get(0);
        File f = FeedStore.audioFile(this, latest.id);
        if (!f.exists() || f.length() == 0) {
            startDownload(latest, 0, false);
        }
    }

    private void renderLatest() {
        if (episodes.isEmpty()) {
            tvLatestTitle.setText("暂无节目");
            tvLatestMeta.setText("点击刷新获取最新节目");
            btnPlay.setText(getString(R.string.btn_play));
            return;
        }
        Episode ep = episodes.get(0);
        tvLatestTitle.setText(ep.title);
        tvLatestMeta.setText(ep.date + " · " + ep.slotLabel() + " · " + fmtDuration(ep.durationSec * 1000L)
                + " · " + String.format(Locale.US, "%.1f MB", ep.size / 1e6));
    }

    private void renderList() {
        listContainer.removeAllViews();
        tvListHeader.setText("往期节目（" + episodes.size() + "）");
        Episode cur = service != null ? service.getCurrent() : null;
        PlayerService.State st = service != null ? service.getState() : PlayerService.State.IDLE;
        LayoutInflater inflater = LayoutInflater.from(this);
        for (int i = 0; i < episodes.size(); i++) {
            final Episode ep = episodes.get(i);
            final int idx = i;
            View row = inflater.inflate(R.layout.item_episode, listContainer, false);
            TextView t = row.findViewById(R.id.tvEpTitle);
            TextView m = row.findViewById(R.id.tvEpMeta);
            boolean isCur = cur != null && cur.id.equals(ep.id);
            row.setBackgroundResource(isCur ? R.drawable.bg_card_playing : R.drawable.bg_card);
            row.findViewById(R.id.viewAccent).setVisibility(isCur ? View.VISIBLE : View.INVISIBLE);
            t.setText(ep.title);
            File f = FeedStore.audioFile(this, ep.id);
            StringBuilder sb = new StringBuilder();
            sb.append(ep.date).append(" ").append(ep.slotLabel())
                    .append(" · ").append(fmtDuration(ep.durationSec * 1000L));
            if (f.exists() && f.length() > 0) {
                long pos = progress.getPosition(ep.id);
                if (isCur && (st == PlayerService.State.PLAYING || st == PlayerService.State.PAUSED)) {
                    sb.append(" · ").append(st == PlayerService.State.PLAYING ? "正在播放" : "已暂停");
                } else if (progress.isFinished(ep.id, ep.durationSec * 1000L)) {
                    sb.append(" · 已听完");
                } else if (pos > 0) {
                    sb.append(" · 已听 ").append(fmtDuration(pos));
                } else {
                    sb.append(" · 已下载");
                }
            } else {
                sb.append(" · 未下载");
            }
            m.setText(sb.toString());
            row.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    playEpisode(ep, idx);
                }
            });
            listContainer.addView(row);
        }
    }

    private void updateUi() {
        if (episodes.isEmpty()) {
            btnPlay.setText(getString(R.string.btn_play));
        } else if (service != null && service.getCurrent() != null
                && isLatest(service.getCurrent())) {
            PlayerService.State st = service.getState();
            if (st == PlayerService.State.PLAYING) {
                btnPlay.setText(getString(R.string.btn_pause));
            } else if (st == PlayerService.State.PAUSED) {
                btnPlay.setText(getString(R.string.btn_resume) + " " + fmtDuration(service.getPosition()));
            } else if (st == PlayerService.State.PREPARING) {
                btnPlay.setText("准备中…");
            } else {
                btnPlay.setText(getString(R.string.btn_play));
            }
        } else {
            btnPlay.setText(getString(R.string.btn_play));
        }

        if (service == null) {
            btnToggle.setText(getString(R.string.btn_play));
            tvTime.setText("00:00 / 00:00");
            seekBar.setProgress(0);
            if (tvDebug != null) tvDebug.setText("诊断：服务未绑定");
            return;
        }
        if (service.getState() == PlayerService.State.ERROR) {
            tvStatus.setText("播放失败：" + service.getLastError());
        } else if (service.getState() == PlayerService.State.PREPARING) {
            tvStatus.setText("正在缓冲音频…");
        }
        long pos = service.getPosition();
        long dur = service.getDuration();
        if (dur <= 0 && service.getCurrent() != null) {
            dur = service.getCurrent().durationSec * 1000L;
        }
        tvTime.setText(fmtDuration(pos) + " / " + fmtDuration(dur));
        if (!userSeeking && dur > 0) {
            seekBar.setProgress((int) (pos * 1000L / dur));
        }
        PlayerService.State st = service.getState();
        if (st == PlayerService.State.PLAYING) btnToggle.setText(getString(R.string.btn_pause));
        else if (st == PlayerService.State.PREPARING) btnToggle.setText("准备中…");
        else btnToggle.setText(getString(R.string.btn_play));
        if (tvDebug != null) {
            Episode cur = service.getCurrent();
            String err = service.getLastError();
            tvDebug.setText("诊断：服务已绑定 · 状态=" + st + " · 源=" + store.lastSource()
                    + (cur != null ? " · 文件=" + FeedStore.audioFile(this, cur.id).length() + "B" : "")
                    + (err.isEmpty() ? "" : " · 错误=" + err));
        }
    }

    private void showSettings() {
        LinearLayout ll = new LinearLayout(this);
        ll.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        ll.setPadding(pad, pad / 2, pad, 0);

        TextView tv1 = new TextView(this);
        tv1.setText("订阅源地址（每行一个，按顺序尝试）：");
        tv1.setTextColor(getResources().getColor(R.color.text_primary));
        ll.addView(tv1);

        final EditText et = new EditText(this);
        et.setText(Config.sourcesText(this));
        et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        et.setMinLines(4);
        et.setTextSize(14);
        ll.addView(et, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));

        final CheckBox cb = new CheckBox(this);
        cb.setText("后台预下载最新一集（离线可听）");
        cb.setTextColor(getResources().getColor(R.color.text_primary));
        cb.setChecked(Config.autoDownload(this));
        ll.addView(cb);

        TextView tv2 = new TextView(this);
        tv2.setText("播放速度：");
        tv2.setTextColor(getResources().getColor(R.color.text_primary));
        ll.addView(tv2);

        final Spinner sp = new Spinner(this);
        String[] speeds = getResources().getStringArray(R.array.speeds);
        ArrayAdapter<String> ad = new ArrayAdapter<String>(this,
                android.R.layout.simple_spinner_dropdown_item, speeds);
        sp.setAdapter(ad);
        float curSpeed = Config.speed(this);
        for (int i = 0; i < speeds.length; i++) {
            if (Math.abs(Float.parseFloat(speeds[i]) - curSpeed) < 0.01f) {
                sp.setSelection(i);
                break;
            }
        }
        ll.addView(sp);

        Button clearBtn = new Button(this);
        clearBtn.setText("清除缓存（已下载音频与收听进度）");
        clearBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                clearCache();
                toast("已清除缓存");
            }
        });
        ll.addView(clearBtn);

        new AlertDialog.Builder(this)
                .setTitle("设置")
                .setView(ll)
                .setPositiveButton("保存", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface dialog, int which) {
                        Config.setSources(MainActivity.this, et.getText().toString());
                        Config.setAutoDownload(MainActivity.this, cb.isChecked());
                        float spd = Float.parseFloat((String) sp.getSelectedItem());
                        Config.setSpeed(MainActivity.this, spd);
                        if (service != null) service.setSpeed(spd);
                        store = new FeedStore(MainActivity.this, Config.sources(MainActivity.this));
                        tvStatus.setText("设置已保存，点击刷新生效");
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void clearCache() {
        String keepId = (service != null && service.getCurrent() != null
                && service.getState() == PlayerService.State.PLAYING) ? service.getCurrent().id : null;
        long keepPos = service != null ? service.getPosition() : 0;
        for (File f : FeedStore.allDownloaded(this)) {
            String name = f.getName();
            String id = name.substring(0, name.length() - 4);
            if (id.equals(keepId)) continue;
            f.delete();
        }
        progress.clearAll();
        if (keepId != null) progress.setPosition(keepId, keepPos);
        renderList();
    }

    private static String fmtDuration(long ms) {
        if (ms < 0) ms = 0;
        long total = ms / 1000;
        long h = total / 3600;
        long m = (total % 3600) / 60;
        long s = total % 60;
        if (h > 0) return String.format(Locale.US, "%d:%02d:%02d", h, m, s);
        return String.format(Locale.US, "%02d:%02d", m, s);
    }

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }
}
