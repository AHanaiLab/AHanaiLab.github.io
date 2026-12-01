#!/usr/bin/env python3
"""公開用のコピーを作る。個人・環境に結びつく情報を取り除き、残っていないかを自動で調べる。

使い方(自分の手元で実行する):
  1. public/deny.example.txt を、tools/../deny.txt などにコピーして、自分の名前・メールアドレス・
     所属のドメイン・AWS のアカウントID・実際のイベント名などを、1行に1つ書く(deny.txt は、公開しない)
  2. python3 tools/make_public.py --deny-file deny.txt --author "Akiko Hanai" --out ../oekaki-box-public
  3. 「問題なし」と出たら、できたフォルダを、新しい GitHub のリポジトリとして公開する

何をするか:
  - .aws-sam / inbox / unity_export など、公開しないものを除いて、コピーする
  - 画面の文言(config.js)・README・LICENSE・CI の設定を、public/ の汎用のものに差し替える
  - 受付期間の既定値を消す(デプロイのときに、必ず指定する形にする)。イベントの日付を、例の日付に置き換える
  - --author を指定すると、LICENSE の著作権者を、その名前にする(deny-file の言葉のうち、この名前に含まれるものは、LICENSE だけ許す)
  - メールアドレス、AWS のアカウントID、API / CloudFront のID、バケット名、キー、--deny-file の文字列が
    残っていないかを調べる。1つでも見つかれば、エラーで終了する(公開してはいけない)
"""
import argparse
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".aws-sam", "inbox", "unity_export", "__pycache__", ".git", "public", "tripo_try_out", "node_modules"}
SKIP_FILES = {"tools/make_public.py", "deny.txt"}
DATE_MAP = {   # イベントの実際の日付 → 例の日付
    "2026-10-01T00:00:00+09:00": "2026-04-01T00:00:00+09:00",
    "2026-11-20T23:59:59+09:00": "2026-04-30T23:59:59+09:00",
    "2026-10-31T23:59:59+09:00": "2026-04-30T23:59:59+09:00",
    "2026-10-24T00:00:00+09:00": "2026-04-01T00:00:00+09:00",
    "2026-11-25T23:59:59+09:00": "2026-04-30T23:59:59+09:00",
    "2026/10/01": "2026/04/01", "2026/11/20": "2026/04/30",
}
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.invalid"}
PATTERNS = {
    "メールアドレス": re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b"),   # 末尾が英字(python@3.12 などの、バージョン表記は除く)
    "AWS のアカウントID(12桁)": re.compile(r"(?<![\dA-Za-z])\d{12}(?![\dA-Za-z])"),
    "API Gateway の実際のID": re.compile(r"\b[a-z0-9]{8,12}\.execute-api\."),
    "CloudFront の実際のドメイン": re.compile(r"\bd[a-z0-9]{11,14}\.cloudfront\.net"),
    "S3 の実際のバケット名": re.compile(r"oekaki-box-(?:frontendbucket|inboxbucket)-[a-z0-9]+"),
    "Tripo のキー": re.compile(r"\bts[kc]_[A-Za-z0-9_-]{16,}"),
    "Tripo の client_id": re.compile(r"\btcli_[A-Za-z0-9_-]{8,}"),
    "AWS のアクセスキー": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
}


def copy_tree(out):
    for dp, dns, fns in os.walk(ROOT):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        rel_dir = os.path.relpath(dp, ROOT)
        for fn in fns:
            rel = os.path.normpath(os.path.join(rel_dir, fn))
            if rel in SKIP_FILES or fn.endswith((".pyc", ".DS_Store")):
                continue
            dst = os.path.join(out, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(dp, fn), dst)


def overlay(out):
    pub = os.path.join(ROOT, "public")
    for src, dst in (("README.md", "README.md"), ("LICENSE", "LICENSE"), ("config.js", "frontend/config.js"), ("ci.yml", ".github/workflows/ci.yml")):
        os.makedirs(os.path.dirname(os.path.join(out, dst)) or out, exist_ok=True)
        shutil.copy2(os.path.join(pub, src), os.path.join(out, dst))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def transform(out):
    # 受付期間の既定値を消す → デプロイのときに、必ず指定する
    p = os.path.join(out, "template.yaml")
    t = read(p)
    for name in ("OpenFrom", "OpenUntil"):
        t, n = re.subn(rf'(  {name}:\n    Type: String\n)    Default: "[^"]*"\n', r"\1", t)
        assert n == 1, f"template.yaml の {name} の既定値が、見つかりません"
    write(p, t)
    # deploy.sh: OPEN_FROM / OPEN_UNTIL を必須にする
    p = os.path.join(out, "deploy.sh")
    t = read(p)
    anchor = 'cd "$(dirname "$0")"\n'
    assert anchor in t
    t = t.replace(anchor, anchor + ': "${OPEN_FROM:?OPEN_FROM を指定してください (例: 2026-04-01T00:00:00+09:00)}"\n'
                                   ': "${OPEN_UNTIL:?OPEN_UNTIL を指定してください (例: 2026-04-30T23:59:59+09:00)}"\n', 1)
    write(p, t)
    # 文字列の置き換え(全ファイル)
    repl = dict(DATE_MAP)
    repl.update({"jp.ahanailab.oekaki-autofetch": "com.example.oekaki-autofetch", "~/AHanaiLab.github.io/oekaki-box": "path/to/oekaki-box"})
    for dp, _, fns in os.walk(out):
        for fn in fns:
            path = os.path.join(dp, fn)
            try:
                text = read(path)
            except UnicodeDecodeError:
                continue
            new = text
            for a, b in repl.items():
                new = new.replace(a, b)
            if new != text:
                write(path, new)


def scan(out, deny, author=""):
    hits = []
    author_words = {w.lower() for w in deny if author and w.lower() in author.lower()}   # 作者名に含まれる言葉は、LICENSE だけ許す
    for dp, _, fns in os.walk(out):
        for fn in fns:
            path = os.path.join(dp, fn)
            try:
                lines = read(path).splitlines()
            except UnicodeDecodeError:
                continue
            for i, line in enumerate(lines, 1):
                for label, pat in PATTERNS.items():
                    for m in pat.finditer(line):
                        if label == "メールアドレス" and m.group(1).lower() in ALLOWED_EMAIL_DOMAINS:
                            continue
                        hits.append((os.path.relpath(path, out), i, label, m.group(0)))
                low = line.lower()
                for word in deny:
                    if word.lower() in low and not (word.lower() in author_words and os.path.relpath(path, out) == "LICENSE"):
                        hits.append((os.path.relpath(path, out), i, "deny-file の文字列", word))
    return hits


def main():
    ap = argparse.ArgumentParser(description="公開用のコピーを作る")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(ROOT), "oekaki-box-public"))
    ap.add_argument("--deny-file", help="残っていてはいけない文字列の一覧(1行に1つ)")
    ap.add_argument("--author", help="LICENSE の著作権者の名前(例: \"Akiko Hanai\")。省略すると、oekaki-box authors")
    ap.add_argument("--force", action="store_true", help="出力先がすでにあれば、消して作り直す")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    if os.path.exists(out):
        if not a.force:
            sys.exit(f"{out} がすでにあります。--force で作り直せます")
        shutil.rmtree(out)
    deny = []
    if a.deny_file:
        deny = [l.strip() for l in read(a.deny_file).splitlines() if l.strip() and not l.startswith("#")]
    else:
        print("注意: --deny-file が無いので、名前やドメインの検査はできません(メールアドレスやIDだけを調べます)")
    copy_tree(out)
    overlay(out)
    transform(out)
    if a.author:
        lic = os.path.join(out, "LICENSE")
        write(lic, read(lic).replace("oekaki-box authors", a.author))
    hits = scan(out, deny, a.author or "")
    files = sum(len(f) for _, _, f in os.walk(out))
    if hits:
        print(f"\n公開してはいけない情報が、{len(hits)} 件、残っています:")
        for rel, line, label, text in hits:
            print(f"  {rel}:{line}  [{label}]  {text}")
        sys.exit(1)
    print(f"問題なし: {files} ファイルを {out} に作りました(検査: メール・アカウントID・各種ID・キー" + (f"・deny-file {len(deny)} 件)" if deny else ")"))


if __name__ == "__main__":
    main()
