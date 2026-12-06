//! lhx — ядро провідника LocalHub: швидкий огляд теки, дерево, пошук по іменам
//! та автопошук тек із моделлями/вагами. Тільки std — жодних зовнішніх crate.
//! Архітектурно — headless-нащадок ідеї Arke (crates/core + indexd): фоновий
//! індекс імен у пам'яті, обхід теки явним стеком, групування модельованих
//! тек за розміром.
use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// Розширення моделей/ваг, які вміє розпізнавати автопошук.
pub const MODEL_EXTS: [&str; 8] =
    ["gguf", "safetensors", "ggml", "pt", "bin", "onnx", "ckpt", "pth"];

/// Теки, які обхід ніколи не забирає (кеші/артефакти збірки).
pub const SKIP_DIRS: [&str; 6] =
    [".git", "node_modules", "target", "__pycache__", ".venv", ".cache"];

#[derive(Clone, Debug)]
pub struct Entry {
    pub name: String,
    pub path: String,
    pub is_dir: bool,
    pub size: u64,
    pub mtime: u64,
    pub ext: String,
}

#[derive(Clone, Debug)]
pub struct ModelDir {
    pub dir: String,
    pub count: usize,
    pub total_size: u64,
    pub kinds: Vec<String>,
    pub samples: Vec<String>,
}

pub fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Розширення імені у нижньому регістрі без крапки; "" якщо крапки нема або
/// вона на початку (.hidden — dotfile, не розширення).
pub fn ext_of(name: &str) -> String {
    match name.rfind('.') {
        Some(i) if i > 0 && i + 1 < name.len() => name[i + 1..].to_lowercase(),
        _ => String::new(),
    }
}

/// Екранування рядка для JSON ( лапки, слеші, керуючі; решта — як є, UTF-8 ).
pub fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

/// Entry -> JSON-об'єкт (ключі збігаються з Python-фолбеком storage_core).
pub fn entry_json(e: &Entry) -> String {
    format!(
        "{{\"name\":\"{}\",\"path\":\"{}\",\"is_dir\":{},\"size\":{},\"mtime\":{},\"ext\":\"{}\"}}",
        json_escape(&e.name),
        json_escape(&e.path),
        e.is_dir,
        e.size,
        e.mtime,
        json_escape(&e.ext)
    )
}

pub fn entries_json(list: &[Entry]) -> String {
    let mut out = String::from("[");
    for (i, e) in list.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(&entry_json(e));
    }
    out.push(']');
    out
}

fn stat_entry(p: &Path) -> Option<Entry> {
    let md = fs::metadata(p).ok()?;
    let name = p.file_name()?.to_string_lossy().to_string();
    let is_dir = md.is_dir();
    let ext = if is_dir { String::new() } else { ext_of(&name) };
    Some(Entry {
        name,
        path: p.to_string_lossy().to_string(),
        is_dir,
        size: if is_dir { 0 } else { md.len() },
        mtime: md
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs())
            .unwrap_or(0),
        ext,
    })
}

/// Прямі нащадки теки. Теки завжди перші; далі — сортування за полем
/// (name|size|mtime|ext), desc перевертає порядок.
pub fn list_dir(path: &Path, sort: &str, desc: bool) -> Result<Vec<Entry>, String> {
    let rd = fs::read_dir(path).map_err(|e| e.to_string())?;
    let mut out: Vec<Entry> = Vec::new();
    for it in rd.flatten() {
        if let Some(e) = stat_entry(&it.path()) {
            out.push(e);
        }
    }
    let key = |e: &Entry| -> (u64, String) {
        match sort {
            "size" => (e.size, String::new()),
            "mtime" => (e.mtime, String::new()),
            "ext" => (0, e.ext.clone()),
            _ => (0, e.name.to_lowercase()),
        }
    };
    out.sort_by(|a, b| {
        a.is_dir
            .cmp(&b.is_dir)
            .reverse()
            .then_with(|| {
                let (ka, sa) = key(a);
                let (kb, sb) = key(b);
                let ord = if sort == "size" || sort == "mtime" {
                    ka.cmp(&kb)
                } else {
                    sa.cmp(&sb).then(ka.cmp(&kb))
                };
                if desc {
                    ord.reverse()
                } else {
                    ord
                }
            })
    });
    Ok(out)
}

/// Дерево: прямі підапки теки (для лінивого розкриття pane-навігації).
pub fn tree_dirs(path: &Path) -> Result<Vec<Entry>, String> {
    let all = list_dir(path, "name", false)?;
    Ok(all.into_iter().filter(|e| e.is_dir).collect())
}

/// Рекурсивний обхід файлів явним стеком: приховані теки та SKIP_DIRS
/// пропускаються; глибина <= max_depth; усього не більше cap записів.
pub fn walk_files(root: &Path, max_depth: u32, cap: usize) -> Vec<Entry> {
    let mut out: Vec<Entry> = Vec::new();
    if cap == 0 || !root.is_dir() {
        return out;
    }
    let mut stack: Vec<(PathBuf, u32)> = vec![(root.to_path_buf(), 0)];
    while let Some((dir, depth)) = stack.pop() {
        let rd = match fs::read_dir(&dir) {
            Ok(rd) => rd,
            Err(_) => continue,
        };
        for it in rd.flatten() {
            let p = it.path();
            let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
            let is_dir = p.is_dir();
            if is_dir {
                let hidden = name.starts_with('.');
                let skipped = SKIP_DIRS.contains(&name.as_str());
                if hidden || skipped || depth + 1 >= max_depth {
                    continue;
                }
                stack.push((p, depth + 1));
            } else if let Some(e) = stat_entry(&p) {
                out.push(e);
                if out.len() >= cap {
                    return out;
                }
            }
        }
    }
    out
}

/// Пошук підрядка в іменах (без урахування регістру) + фільтр розширення.
/// Повертає (збіги до limit, чи обрізано).
pub fn search_files(files: &[Entry], q: &str, ext: &str, limit: usize) -> (Vec<Entry>, bool) {
    let q = q.trim().to_lowercase();
    let ext = ext.trim().trim_start_matches('.').to_lowercase();
    let mut hits: Vec<Entry> = Vec::new();
    let mut truncated = false;
    for e in files {
        let ok_q = q.is_empty() || e.name.to_lowercase().contains(&q);
        let ok_e = ext.is_empty() || e.ext == ext;
        if ok_q && ok_e {
            if hits.len() >= limit {
                truncated = true;
                break;
            }
            hits.push(e.clone());
        }
    }
    (hits, truncated)
}

/// Групування модельних файлів по батьківських теках; сортування за сумарним
/// розміром (найбільші перші), максимум 60 тек.
pub fn models_dirs(files: &[Entry]) -> Vec<ModelDir> {
    let mut map: BTreeMap<String, (usize, u64, Vec<String>, Vec<String>)> = BTreeMap::new();
    for e in files.iter().filter(|e| MODEL_EXTS.contains(&e.ext.as_str())) {
        let parent = match e.path.rfind(['/', '\\']) {
            Some(i) => e.path[..i].to_string(),
            None => ".".to_string(),
        };
        let slot = map.entry(parent).or_insert_with(|| (0, 0, Vec::new(), Vec::new()));
        slot.0 += 1;
        slot.1 += e.size;
        if !slot.2.iter().any(|k| *k == e.ext) {
            slot.2.push(e.ext.clone());
        }
        if slot.3.len() < 5 {
            slot.3.push(e.name.clone());
        }
    }
    let mut out: Vec<ModelDir> = map
        .into_iter()
        .map(|(dir, (count, total, mut kinds, samples))| {
            kinds.sort();
            ModelDir { dir, count, total_size: total, kinds, samples }
        })
        .collect();
    out.sort_by(|a, b| b.total_size.cmp(&a.total_size).then(a.dir.cmp(&b.dir)));
    out.truncate(60);
    out
}

/// Рекурсивний розмір теки: (байти, файли, теки). Обмежники: глибина 12,
/// 1e6 записів — від величезних домашніх каталогів daemon не зависає.
pub fn dir_size(root: &Path) -> (u64, u64, u64) {
    let mut total = 0u64;
    let mut files = 0u64;
    let mut dirs = 0u64;
    let mut stack: Vec<(PathBuf, u32)> = vec![(root.to_path_buf(), 0)];
    while let Some((dir, depth)) = stack.pop() {
        if files + dirs > 1_000_000 || depth > 12 {
            break;
        }
        let rd = match fs::read_dir(&dir) {
            Ok(rd) => rd,
            Err(_) => continue,
        };
        for it in rd.flatten() {
            let p = it.path();
            match fs::metadata(&p) {
                Ok(md) if md.is_dir() => {
                    dirs += 1;
                    stack.push((p, depth + 1));
                }
                Ok(md) => {
                    files += 1;
                    total += md.len();
                }
                Err(_) => {}
            }
        }
    }
    (total, files, dirs)
}

/// Читає roots-файл панелі ([{"name":...,"path":...}]) hand-rolled-сканером:
/// витягує значення ключа "path", розпізнаючи \\" і \\\\; лаганя file -> [].
pub fn read_roots_file(path: &Path) -> Vec<PathBuf> {
    let text = match fs::read_to_string(path) {
        Ok(t) => t,
        Err(_) => return Vec::new(),
    };
    let mut out: Vec<PathBuf> = Vec::new();
    let bytes = text.as_bytes();
    let mut i = 0usize;
    let needle = b"\"path\"";
    while i + needle.len() <= bytes.len() {
        if &bytes[i..i + needle.len()] == needle {
            // пропустити ":" і пробіли до лапки
            let mut j = i + needle.len();
            while j < bytes.len() && (bytes[j] == b':' || bytes[j] == b' ' || bytes[j] == b'\n' || bytes[j] == b'\t' || bytes[j] == b'\r') {
                j += 1;
            }
            if j < bytes.len() && bytes[j] == b'"' {
                j += 1;
                let mut val = String::new();
                while j < bytes.len() {
                    match bytes[j] {
                        b'\\' if j + 1 < bytes.len() => {
                            val.push(bytes[j + 1] as char);
                            j += 2;
                        }
                        b'"' => break,
                        _ => {
                            val.push(bytes[j] as char);
                            j += 1;
                        }
                    }
                }
                if !val.trim().is_empty() {
                    out.push(PathBuf::from(val.trim()));
                }
                i = j + 1;
                continue;
            }
        }
        i += 1;
    }
    out
}

/// Індекс імен файлів коренів у пам'яті (нащадок ідеї Arke indexd).
#[derive(Clone, Debug, Default)]
pub struct Index {
    pub files: Vec<Entry>,
    pub roots: Vec<String>,
    pub built_at: u64,
}

/// Будує індекс: корені з roots-файла; якщо файл порожній/відсутній — home.
pub fn build_index(roots_file: &Path, home: &Path) -> Index {
    let mut roots = read_roots_file(roots_file);
    if roots.is_empty() && home.is_dir() {
        roots.push(home.to_path_buf());
    }
    let strs: Vec<String> = roots.iter().map(|r| r.to_string_lossy().to_string()).collect();
    let mut files: Vec<Entry> = Vec::new();
    const CAP: usize = 300_000;
    for r in &roots {
        if !r.is_dir() {
            continue;
        }
        let left = CAP.saturating_sub(files.len());
        files.extend(walk_files(r, 8, left));
        if files.len() >= CAP {
            break;
        }
    }
    Index { files, roots: strs, built_at: now_secs() }
}

/// HashMap-версія індексу для швидких запитів (name -> entries) — не
/// використовуються в daemon-прототипі, лишені для паритету з Arke core.
#[allow(dead_code)]
pub fn index_by_name(files: &[Entry]) -> HashMap<String, Vec<usize>> {
    let mut m: HashMap<String, Vec<usize>> = HashMap::new();
    for (i, e) in files.iter().enumerate() {
        m.entry(e.name.clone()).or_default().push(i);
    }
    m
}
