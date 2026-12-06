//! Тести lhx: list/tree/walk/search/models/size/roots-file/JSON — на
//! контрольованому дереві у temp-директорії (std-only, без tempfile).
use std::fs;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use lhx::{dir_size, entry_json, ext_of, json_escape, list_dir, models_dirs, now_secs,
          read_roots_file, search_files, tree_dirs, walk_files, Entry, MODEL_EXTS};

fn base_dir(tag: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let p = std::env::temp_dir().join(format!("lhx-test-{}-{}-{}", tag, std::process::id(), nanos));
    fs::create_dir_all(&p).unwrap();
    p
}

/// Дерево фікстури:
///   base/a.gguf (10), base/b.gguf (20)
///   base/models/c.safetensors (30)
///   base/sub/d.ggml (40)
///   base/.hidden/x.gguf (50)      — має пропуститись
///   base/node_modules/y.gguf (60) — має пропуститись
///   base/notes.txt (70)
fn fixture(tag: &str) -> PathBuf {
    let base = base_dir(tag);
    fs::write(base.join("a.gguf"), vec![0u8; 10]).unwrap();
    fs::write(base.join("b.gguf"), vec![0u8; 20]).unwrap();
    fs::create_dir_all(base.join("models")).unwrap();
    fs::write(base.join("models/c.safetensors"), vec![0u8; 30]).unwrap();
    fs::create_dir_all(base.join("sub")).unwrap();
    fs::write(base.join("sub/d.ggml"), vec![0u8; 40]).unwrap();
    fs::create_dir_all(base.join(".hidden")).unwrap();
    fs::write(base.join(".hidden/x.gguf"), vec![0u8; 50]).unwrap();
    fs::create_dir_all(base.join("node_modules")).unwrap();
    fs::write(base.join("node_modules/y.gguf"), vec![0u8; 60]).unwrap();
    fs::write(base.join("notes.txt"), vec![0u8; 70]).unwrap();
    base
}

fn names(list: &[Entry]) -> Vec<String> {
    list.iter().map(|e| e.name.clone()).collect()
}

#[test]
fn ext_of_works() {
    assert_eq!(ext_of("model.GGUF"), "gguf");
    assert_eq!(ext_of("a.b.safetensors"), "safetensors");
    assert_eq!(ext_of("noext"), "");
    assert_eq!(ext_of(".hidden"), "");
}

#[test]
fn json_escape_works() {
    assert_eq!(json_escape("a\"b\\c"), "a\\\"b\\\\c");
    assert_eq!(json_escape("t\tab\n"), "t\\tab\\n");
    assert_eq!(json_escape("укр"), "укр");
    let e = Entry { name: "x\"y".into(), path: "p".into(), is_dir: false, size: 1, mtime: 2, ext: "gguf".into() };
    assert!(entry_json(&e).contains("x\\\"y"));
}

#[test]
fn list_dirs_first_then_name() {
    let base = fixture("list");
    let list = list_dir(&base, "name", false).unwrap();
    let n = names(&list);
    // теки перші: .hidden, models, node_modules, sub (4 теки, алфавіт)
    assert!(n.iter().take(4).all(|x| matches!(x.as_str(), "models" | "sub" | "node_modules" | ".hidden")));
    // далі файли за name: a.gguf, b.gguf, notes.txt
    let files: Vec<&String> = n.iter().skip(4).filter(|x| x.ends_with(".gguf") || x.ends_with(".txt")).collect();
    assert_eq!(files, vec![&"a.gguf".to_string(), &"b.gguf".to_string(), &"notes.txt".to_string()]);
    fs::remove_dir_all(&base).ok();
}

#[test]
fn list_sort_size_desc_and_ext() {
    let base = fixture("sort");
    let by_size = list_dir(&base, "size", true).unwrap();
    let files: Vec<Entry> = by_size.into_iter().filter(|e| !e.is_dir).collect();
    let sizes: Vec<u64> = files.iter().map(|e| e.size).collect();
    assert!(sizes.windows(2).all(|w| w[0] >= w[1]));
    let by_ext = list_dir(&base, "ext", false).unwrap();
    assert_eq!(by_ext.last().unwrap().name, "notes.txt"); // ext "txt" > "gguf"
    fs::remove_dir_all(&base).ok();
}

#[test]
fn tree_dirs_only_dirs() {
    let base = fixture("tree");
    let dirs = tree_dirs(&base).unwrap();
    let n = names(&dirs);
    assert!(n.contains(&"models".to_string()));
    assert!(n.contains(&"sub".to_string()));
    assert!(!n.contains(&"a.gguf".to_string()));
    fs::remove_dir_all(&base).ok();
}

#[test]
fn walk_skips_hidden_and_cap() {
    let base = fixture("walk");
    let files = walk_files(&base, 8, 1000);
    let n = names(&files);
    assert!(!n.contains(&"x.gguf".to_string()), "прихована тека має пропускатись");
    assert!(!n.contains(&"y.gguf".to_string()), "node_modules має пропускатись");
    assert!(n.contains(&"a.gguf".to_string()));
    assert!(n.contains(&"d.ggml".to_string()), "глибина 2 в межах max_depth");
    // cap: максимум 2 файли
    let capped = walk_files(&base, 8, 2);
    assert_eq!(capped.len(), 2);
    fs::remove_dir_all(&base).ok();
}

#[test]
fn search_substring_and_ext() {
    let base = fixture("search");
    let files = walk_files(&base, 8, 1000);
    let (hits, trunc) = search_files(&files, "GGUF", "", 100);
    assert!(!trunc);
    assert_eq!(names(&hits), vec!["a.gguf", "b.gguf"]); // регстр не важливий
    let (hits2, _) = search_files(&files, "", "safetensors", 100);
    assert_eq!(names(&hits2), vec!["c.safetensors".to_string()]);
    let (hits3, trunc3) = search_files(&files, "", "", 1);
    assert!(trunc3);
    assert_eq!(hits3.len(), 1);
    fs::remove_dir_all(&base).ok();
}

#[test]
fn models_dirs_groups_and_sorts() {
    let base = fixture("models");
    let files = walk_files(&base, 8, 1000);
    let dirs = models_dirs(&files);
    // base: a.gguf(10)+b.gguf(20)+notes.txt — txt не модельний → 2 файли, 30 байт
    // base/models: c.safetensors(30)
    // base/sub: d.ggml(40)
    assert_eq!(dirs.len(), 3);
    assert_eq!(dirs[0].dir, base.join("sub").to_string_lossy()); // 40 > 30 > 30...
    assert_eq!(dirs[0].total_size, 40);
    assert_eq!(dirs[0].kinds, vec!["ggml".to_string()]);
    let main_slot = dirs.iter().find(|d| d.dir == base.to_string_lossy()).unwrap();
    assert_eq!(main_slot.count, 2);
    assert_eq!(main_slot.total_size, 30);
    let mut kinds = main_slot.kinds.clone();
    kinds.sort();
    assert_eq!(kinds, vec!["gguf".to_string()]);
    assert!(dirs.iter().all(|d| d.samples.len() <= 5));
    fs::remove_dir_all(&base).ok();
}

#[test]
fn dir_size_recursive() {
    let base = fixture("size");
    let (total, files, dirs) = dir_size(&base);
    assert_eq!(files, 7); // a, b, notes, c, d, x(.hidden), y(node_modules)
    assert_eq!(total, 10 + 20 + 30 + 40 + 50 + 60 + 70);
    assert!(dirs >= 4); // models, sub, .hidden, node_modules
    fs::remove_dir_all(&base).ok();
}

#[test]
fn roots_file_parses_and_survives_escapes() {
    let base = base_dir("roots");
    let rf = base.join("roots.json");
    fs::write(
        &rf,
        "[\n  {\"name\": \"a\", \"path\": \"C:\\\\Users\\\\x\\\\models\"},\n  {\"name\": \"b\", \"path\": \"/home/y/qwen\"}\n]\n",
    )
    .unwrap();
    let roots = read_roots_file(&rf);
    assert_eq!(roots.len(), 2);
    assert_eq!(roots[0].to_string_lossy(), "C:\\Users\\x\\models");
    assert_eq!(roots[1].to_string_lossy(), "/home/y/qwen");
    // порожній/відсутній файл
    assert!(read_roots_file(&base.join("nope.json")).is_empty());
    fs::remove_dir_all(&base).ok();
}

#[test]
fn walk_depth_limit() {
    let base = base_dir("depth");
    let mut p = base.clone();
    for i in 0..6 {
        p = p.join(format!("d{}", i));
        fs::create_dir_all(&p).unwrap();
    }
    fs::write(p.join("deep.gguf"), b"x").unwrap();
    let at3 = walk_files(&base, 3, 100); // d0>d1>d2 — deep.gguf на рівні 6
    assert!(at3.iter().all(|e| e.name != "deep.gguf"));
    let at9 = walk_files(&base, 9, 100);
    assert!(at9.iter().any(|e| e.name == "deep.gguf"));
    fs::remove_dir_all(&base).ok();
}

#[test]
fn model_exts_are_lowercase_and_unique() {
    let mut seen = std::collections::HashSet::new();
    for e in MODEL_EXTS {
        assert_eq!(*e, e.to_lowercase());
        assert!(seen.insert(e));
    }
    assert!(MODEL_EXTS.contains(&"gguf"));
    assert!(MODEL_EXTS.contains(&"safetensors"));
}

#[test]
fn now_secs_sane() {
    assert!(now_secs() > 1_700_000_000);
}
