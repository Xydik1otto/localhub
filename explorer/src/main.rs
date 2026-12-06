//! lh-explorer — headless-демон провідника LocalHub: HTTP JSON API над
//! lhx (list/tree/search/models/size/refresh/health). Один порт, thread per
//! connection, жодних зовнішніх crate. Стартує від панелі автоматично.
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, RwLock};
use std::thread;
use std::time::Duration;

use lhx::{build_index, dir_size, entries_json, list_dir, models_dirs, now_secs,
          read_roots_file, search_files, tree_dirs, walk_files, Entry, Index};

const TTL_SECS: u64 = 600;

struct Server {
    index: Arc<RwLock<Index>>,
    roots_file: PathBuf,
    home: PathBuf,
    started: u64,
    refreshing: Arc<AtomicBool>,
}

impl Server {
    fn new(roots_file: PathBuf, home: PathBuf) -> Self {
        Server {
            index: Arc::new(RwLock::new(Index::default())),
            roots_file,
            home,
            started: now_secs(),
            refreshing: Arc::new(AtomicBool::new(false)),
        }
    }

    /// Корені зараз: з roots-файла; якщо порожній — home.
    fn roots(&self) -> Vec<PathBuf> {
        let mut roots = read_roots_file(&self.roots_file);
        if roots.is_empty() && self.home.is_dir() {
            roots.push(self.home.clone());
        }
        roots
    }

    /// Файли для search/models: свіжий індекс або sync-обхід зараз.
    /// Якщо індекс протух — запускає фонове оновлення і одночасно отдає
    /// sync-зріз (cap 100k), щоб перший після TTL запит не був порожнім.
    fn files(&self) -> Vec<Entry> {
        {
            let idx = self.index.read().unwrap();
            if !idx.files.is_empty() && idx.built_at + TTL_SECS > now_secs() {
                return idx.files.clone();
            }
        }
        self.trigger_refresh();
        let mut out: Vec<Entry> = Vec::new();
        for r in self.roots() {
            if !r.is_dir() {
                continue;
            }
            out.extend(walk_files(&r, 8, 100_000usize.saturating_sub(out.len())));
        }
        out
    }

    fn trigger_refresh(&self) {
        if self.refreshing.swap(true, Ordering::AcqRel) {
            return;
        }
        let idx_slot = self.index.clone();
        let roots_file = self.roots_file.clone();
        let home = self.home.clone();
        let flag = self.refreshing.clone();
        thread::spawn(move || {
            let built = build_index(&roots_file, &home);
            *idx_slot.write().unwrap() = built;
            flag.store(false, Ordering::Release);
        });
    }

    fn index_status(&self) -> (usize, u64) {
        let idx = self.index.read().unwrap();
        (idx.files.len(), idx.built_at)
    }
}

fn url_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' if i + 2 < bytes.len() => {
                let hex = &s[i + 1..i + 3];
                match u8::from_str_radix(hex, 16) {
                    Ok(v) => {
                        out.push(v);
                        i += 3;
                    }
                    Err(_) => {
                        out.push(bytes[i]);
                        i += 1;
                    }
                }
            }
            _ => {
                out.push(bytes[i]);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).to_string()
}

fn parse_query(q: &str) -> Vec<(String, String)> {
    q.split('&')
        .filter(|p| !p.is_empty())
        .map(|p| {
            let (k, v) = p.split_once('=').unwrap_or((p, ""));
            (url_decode(k), url_decode(v))
        })
        .collect()
}

fn respond(stream: &mut TcpStream, status: &str, body: &str) {
    let resp = format!(
        "HTTP/1.1 {} \r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n{}",
        status,
        body.len(),
        body
    );
    let _ = stream.write_all(resp.as_bytes());
    let _ = stream.flush();
}

fn read_request(stream: &mut TcpStream) -> Option<String> {
    let mut buf = vec![0u8; 8192];
    let mut acc: Vec<u8> = Vec::new();
    loop {
        let n = stream.read(&mut buf).ok()?;
        if n == 0 {
            break;
        }
        acc.extend_from_slice(&buf[..n]);
        if acc.windows(4).any(|w| w == b"\r\n\r\n") || acc.len() > 65536 {
            break;
        }
    }
    String::from_utf8_lossy(&acc).into_owned().splitn(2, "\r\n\r\n").next().map(String::from)
}

fn handle(mut stream: TcpStream, srv: &Server) {
    let raw = match read_request(&mut stream) {
        Some(r) => r,
        None => return,
    };
    let first = raw.lines().next().unwrap_or("");
    let mut parts = first.split(' ');
    let method = parts.next().unwrap_or("GET").to_uppercase();
    let target = parts.next().unwrap_or("/").to_string();
    let (path, query) = match target.split_once('?') {
        Some((p, q)) => (p.to_string(), parse_query(q)),
        None => (target.clone(), Vec::new()),
    };
    let q = |k: &str| -> String {
        query.iter().find(|(a, _)| a == k).map(|(_, b)| b.clone()).unwrap_or_default()
    };
    let _ = method;

    match path.as_str() {
        "/health" => {
            let (count, built_at) = srv.index_status();
            let roots: Vec<String> = srv.roots().iter().map(|r| r.to_string_lossy().to_string()).collect();
            let body = format!(
                "{{\"ok\":true,\"version\":\"{}\",\"uptime_sec\":{},\"roots\":[{}],\"indexed\":{},\"built_at\":{},\"index_age_sec\":{},\"refreshing\":{}}}",
                lhx::VERSION,
                now_secs().saturating_sub(srv.started),
                roots.iter().map(|r| format!("\"{}\"", r.replace('\\', "\\\\").replace('"', "\\\""))).collect::<Vec<_>>().join(","),
                count,
                built_at,
                now_secs().saturating_sub(built_at),
                srv.refreshing.load(Ordering::Acquire),
            );
            respond(&mut stream, "200 OK", &body);
        }
        "/list" => {
            let p = PathBuf::from(q("path"));
            if !p.is_dir() {
                respond(&mut stream, "400 OK", &format!("{{\"error\":\"не тека: {}\"}}", p.display()));
            } else {
                let sort = q("sort");
                let desc = q("desc") == "1";
                match list_dir(&p, &sort, desc) {
                    Ok(entries) => {
                        let body = format!(
                            "{{\"path\":\"{}\",\"count\":{},\"entries\":{}}}",
                            p.display(),
                            entries.len(),
                            entries_json(&entries)
                        );
                        respond(&mut stream, "200 OK", &body);
                    }
                    Err(e) => respond(&mut stream, "400 OK", &format!("{{\"error\":\"{}\"}}", e.replace('"', "'"))),
                }
            }
        }
        "/tree" => {
            let p = PathBuf::from(q("path"));
            match tree_dirs(&p) {
                Ok(dirs) => {
                    let body = format!("{{\"path\":\"{}\",\"dirs\":{}}}", p.display(), entries_json(&dirs));
                    respond(&mut stream, "200 OK", &body);
                }
                Err(e) => respond(&mut stream, "400 OK", &format!("{{\"error\":\"{}\"}}", e.replace('"', "'"))),
            }
        }
        "/search" => {
            let qq = q("q");
            let ext = q("ext");
            let limit: usize = q("limit").parse().unwrap_or(300).clamp(1, 5000);
            let (hits, truncated) = search_files(&srv.files(), &qq, &ext, limit);
            let body = format!(
                "{{\"q\":\"{}\",\"count\":{},\"truncated\":{},\"files\":{}}}",
                qq.replace('"', "\\\""),
                hits.len(),
                truncated,
                entries_json(&hits)
            );
            respond(&mut stream, "200 OK", &body);
        }
        "/models" => {
            let files = srv.files();
            let dirs = models_dirs(&files);
            let mut body = String::from("{\"dirs\":[");
            for (i, d) in dirs.iter().enumerate() {
                if i > 0 {
                    body.push(',');
                }
                body.push_str(&format!(
                    "{{\"dir\":\"{}\",\"count\":{},\"total_size\":{},\"kinds\":[{}],\"samples\":[{}]}}",
                    d.dir.replace('\\', "\\\\").replace('"', "\\\""),
                    d.count,
                    d.total_size,
                    d.kinds.iter().map(|k| format!("\"{}\"", k)).collect::<Vec<_>>().join(","),
                    d.samples.iter().map(|s| format!("\"{}\"", s.replace('\\', "\\\\").replace('"', "\\\""))).collect::<Vec<_>>().join(",")
                ));
            }
            body.push_str("]}");
            respond(&mut stream, "200 OK", &body);
        }
        "/size" => {
            let p = PathBuf::from(q("path"));
            let (size, files, dirs) = dir_size(&p);
            let body = format!("{{\"path\":\"{}\",\"size\":{},\"files\":{},\"dirs\":{}}}", p.display(), size, files, dirs);
            respond(&mut stream, "200 OK", &body);
        }
        "/refresh" => {
            srv.trigger_refresh();
            respond(&mut stream, "200 OK", "{\"ok\":true,\"starting\":true}");
        }
        "/scan" => {
            // Разовий обхід довільної бази (autoscan): depth/cap параметри.
            let p = PathBuf::from(q("path"));
            let depth: u32 = q("depth").parse().unwrap_or(6).clamp(1, 12);
            let cap: usize = q("cap").parse().unwrap_or(200_000).clamp(1, 400_000);
            let files = walk_files(&p, depth, cap);
            let dirs = models_dirs(&files);
            let mut body = String::from("{\"path\":\"");
            body.push_str(&p.display().to_string().replace('\\', "\\\\").replace('"', "\\\""));
            body.push_str("\",\"files\":");
            body.push_str(&files.len().to_string());
            body.push_str(",\"dirs\":[");
            for (i, d) in dirs.iter().enumerate() {
                if i > 0 {
                    body.push(',');
                }
                body.push_str(&format!(
                    "{{\"dir\":\"{}\",\"count\":{},\"total_size\":{},\"kinds\":[{}],\"samples\":[{}]}}",
                    d.dir.replace('\\', "\\\\").replace('"', "\\\""),
                    d.count,
                    d.total_size,
                    d.kinds.iter().map(|k| format!("\"{}\"", k)).collect::<Vec<_>>().join(","),
                    d.samples.iter().map(|s| format!("\"{}\"", s.replace('\\', "\\\\").replace('"', "\\\""))).collect::<Vec<_>>().join(",")
                ));
            }
            body.push_str("]}");
            respond(&mut stream, "200 OK", &body);
        }
        _ => respond(&mut stream, "404 OK", "{\"error\":\"no such route\"}"),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let mut port: u16 = 8097;
    let mut roots_file: Option<PathBuf> = None;
    let mut home: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--port" => {
                i += 1;
                if let Some(v) = args.get(i) {
                    port = v.parse().unwrap_or(port);
                }
            }
            "--roots-file" => {
                i += 1;
                if let Some(v) = args.get(i) {
                    roots_file = Some(PathBuf::from(v));
                }
            }
            "--home" => {
                i += 1;
                if let Some(v) = args.get(i) {
                    home = Some(PathBuf::from(v));
                }
            }
            "--version" => {
                println!("lh-explorer {}", lhx::VERSION);
                return;
            }
            _ => {}
        }
        i += 1;
    }
    if let Ok(v) = std::env::var("LH_EXPLORER_PORT") {
        if let Ok(p) = v.parse() {
            port = p;
        }
    }
    if roots_file.is_none() {
        roots_file = std::env::var("LH_EXPLORER_ROOTS_FILE").ok().map(PathBuf::from);
    }
    let roots_file = roots_file.unwrap_or_else(|| PathBuf::from("storage_roots.json"));
    let home = home.or_else(|| std::env::var("HOME").ok().map(PathBuf::from))
        .or_else(|| std::env::var("USERPROFILE").ok().map(PathBuf::from))
        .unwrap_or_else(|| PathBuf::from("."));

    let srv = Arc::new(Server::new(roots_file, home));
    // Первинний індекс — фоном, слухати одразу.
    {
        let s = srv.clone();
        thread::spawn(move || {
            let built = build_index(&s.roots_file, &s.home);
            *s.index.write().unwrap() = built;
        });
    }
    let listener = match TcpListener::bind(("127.0.0.1", port)) {
        Ok(l) => l,
        Err(e) => {
            eprintln!("lh-explorer: bind 127.0.0.1:{} failed: {}", port, e);
            std::process::exit(1);
        }
    };
    eprintln!("lh-explorer {} listening on 127.0.0.1:{}", lhx::VERSION, port);
    for stream in listener.incoming() {
        match stream {
            Ok(s) => {
                let srv = srv.clone();
                thread::spawn(move || {
                    s.set_read_timeout(Some(Duration::from_secs(10))).ok();
                    handle(s, &srv);
                });
            }
            Err(_) => break,
        }
    }
}
