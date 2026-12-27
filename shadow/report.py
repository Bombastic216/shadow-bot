"""Turkish weekly/monthly shadow reports. No success claims at low n."""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .store import connect
from .hashes import load_params

TZ = ZoneInfo("Europe/Istanbul")


def fmt(ms):
    if not ms:
        return "—"
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d %H:%M")


def bootstrap_ci(xs, n_boot=2000, seed=160):
    if len(xs) < 8:
        return None
    import random
    rng = random.Random(seed)
    pfs, ers = [], []
    n = len(xs)
    for _ in range(n_boot):
        samp = [xs[rng.randrange(n)] for _ in range(n)]
        wins = [p for p in samp if p["pnl"] > 0]
        losses = [p for p in samp if p["pnl"] <= 0]
        gw = sum(t["pnl"] for t in wins)
        gl = sum(t["pnl"] for t in losses)
        if gl < 0:
            pfs.append(gw / abs(gl))
        else:
            pfs.append(10.0 if gw > 0 else 0.0)
        rs = [t["r"] for t in samp if t["r"] is not None]
        if rs:
            ers.append(sum(rs) / len(rs))
    pfs.sort(); ers.sort()
    def q(a, p):
        if not a:
            return None
        i = min(len(a) - 1, max(0, int(round((p / 100) * (len(a) - 1)))))
        return a[i]
    return {"pf_lo": q(pfs, 5), "pf_hi": q(pfs, 95), "exp_R_lo": q(ers, 5), "exp_R_hi": q(ers, 95)}


def metrics(trades):
    closed = [t for t in trades if t["status"] == "closed" and t["pnl"] is not None]
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] <= 0]
    n = len(closed)
    gw = sum(t["pnl"] for t in wins)
    gl = sum(t["pnl"] for t in losses)
    pf = (gw / abs(gl)) if gl < 0 else (math.inf if gw > 0 else None)
    exp = (sum(t["pnl"] for t in closed) / n) if n else None
    rs = [t["r_multiple"] for t in closed if t["r_multiple"] is not None]
    exp_r = (sum(rs) / len(rs)) if rs else None
    wr = (len(wins) / n * 100.0) if n else None
    fees = sum((t["fee_entry"] or 0) + (t["fee_exit"] or 0) for t in closed)
    funding = sum(t["funding"] or 0 for t in closed)
    slip = sum(t["slippage_usdt"] or 0 for t in closed)
    items = [{"pnl": t["pnl"], "r": t["r_multiple"]} for t in closed]
    return {
        "n": n, "wins": len(wins), "losses": len(losses), "wr": wr, "pf": pf,
        "exp": exp, "exp_r": exp_r, "pnl": sum(t["pnl"] for t in closed) if n else 0.0,
        "fees": fees, "funding": funding, "slip": slip,
        "ci": bootstrap_ci(items),
    }


def corr(a, b):
    if len(a) < 3 or len(b) < 3 or len(a) != len(b):
        return None
    try:
        return statistics.correlation(a, b)
    except Exception:
        return None


def period_bounds(kind: str, ref: datetime | None = None):
    now = ref or datetime.now(TZ)
    if kind == "weekly":
        start = now - timedelta(days=now.weekday())  # Monday
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=7)
        label = start.strftime("%Y-W%W")
    else:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1)
        else:
            end = start.replace(month=start.month + 1)
        label = start.strftime("%Y-%m")
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000), label, start, end


def build_report(db_path: Path, kind: str) -> str:
    params = load_params()
    conn = connect(db_path)
    man = conn.execute("SELECT json FROM manifest WHERE id=1").fetchone()
    manifest = json.loads(man["json"]) if man else {}
    start_ms = int(manifest.get("monitor_start_ms") or 0)
    a, b, label, pstart, pend = period_bounds(kind)
    # clip to monitor start
    a = max(a, start_ms) if start_ms else a
    now = datetime.now(TZ)

    def rows(sql, *args):
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    signals = rows(
        "SELECT * FROM signals WHERE ts_ms>=? AND ts_ms<? ORDER BY ts_ms", a, b
    )
    trades_all = rows("SELECT * FROM trades ORDER BY id")
    trades_p = [t for t in trades_all if (t["exit_ms"] or t["entry_ms"] or 0) >= a and (t["exit_ms"] or t["entry_ms"] or 0) < b]
    closed_p = [t for t in trades_p if t["status"] == "closed"]
    gaps = rows("SELECT * FROM gaps WHERE ts_ms>=? AND ts_ms<?", a, b)
    books = rows("SELECT * FROM books")
    events = rows("SELECT * FROM events WHERE ts_ms>=? AND ts_ms<? AND level IN ('WARN','ERROR')", a, b)

    lines = []
    lines.append(f"# VAROLLAB Shadow Trading — {'haftalık' if kind=='weekly' else 'aylık'} rapor")
    lines.append("")
    lines.append(f"**Dönem:** {pstart.strftime('%Y-%m-%d %H:%M')} → {pend.strftime('%Y-%m-%d %H:%M')} Europe/Istanbul (`{label}`)")
    lines.append(f"**Üretilme:** {now.strftime('%Y-%m-%d %H:%M:%S %Z')}")
    lines.append(f"**İzleme başlangıcı:** {manifest.get('monitor_start_istanbul', '—')}")
    lines.append(f"**Planlanan bitiş (9 ay):** {manifest.get('planned_end_istanbul', '—')}")
    lines.append("**Mod:** yalnızca sanal (shadow). Emir gönderilmez. Parametreler dondurulmuştur.")
    h = manifest.get("hashes") or {}
    lines.append(
        f"**Hash (kısa):** kod `{str(h.get('strategy_code_sha256',''))[:16]}…` · "
        f"params `{str(h.get('params_sha256',''))[:16]}…` · "
        f"freeze `{str(h.get('freeze_file_sha256',''))[:16]}…`"
    )
    lines.append("")
    lines.append("## Özet")
    m = metrics(closed_p)
    lines.append(f"- Sinyal sayısı: **{len(signals)}** (işleme dönüşen: {sum(1 for s in signals if s['status']=='filled')}, atlanan: {sum(1 for s in signals if s['status']=='skipped')}, bekleyen: {sum(1 for s in signals if s['status']=='pending')})")
    lines.append(f"- Sanal işlem (kapanan, dönem): **{m['n']}**")
    lines.append(f"- Net P/L: **{m['pnl']:.4f} USDT**")
    pf_s = "—" if m["pf"] is None else ("inf" if m["pf"] == math.inf else f"{m['pf']:.3f}")
    lines.append(f"- Net Profit Factor: **{pf_s}**")
    lines.append(f"- Expectancy (R): **{'—' if m['exp_r'] is None else f'{m['exp_r']:.3f}'}**")
    lines.append(f"- Win rate: **{'—' if m['wr'] is None else f'{m['wr']:.1f}%'}** ({m['wins']} kazanan / {m['losses']} kaybeden)")
    maxdd = max((float(b["max_dd_pct"]) for b in books), default=0.0)
    lines.append(f"- Maksimum DD (kitaplar, izleme başından, %): **{maxdd:.2f}**")
    lines.append(f"- Komisyon toplamı: {m['fees']:.4f} USDT · funding: {m['funding']:.4f} · kayma (tahmini USDT): {m['slip']:.4f}")
    if m["n"] < 40:
        lines.append("")
        lines.append(f"> **Yetersiz örneklem.** Bu dönemde yalnızca {m['n']} kapalı sanal işlem var. "
                      "Başarı veya başarısızlık ilan edilmez. İstatistiksel belirsizlik yüksektir.")
    if m["ci"]:
        c = m["ci"]
        lines.append(f"- Bootstrap %90 GA (dönem, n={m['n']}): PF {c['pf_lo']:.2f}–{c['pf_hi']:.2f}; exp_R {c['exp_R_lo']:.3f}–{c['exp_R_hi']:.3f}")
        if c["exp_R_lo"] is not None and c["exp_R_lo"] <= 0 <= (c["exp_R_hi"] or 0):
            lines.append("- Güven aralığı «kenar yok»u (exp_R = 0) kapsar; nokta tahminini abartmayın.")
    lines.append("")
    lines.append("## Coin bazında performans")
    lines.append("| Strateji | Sembol | Durum | n | WR % | PF | exp_R | P/L | Max DD % | Özkaynak |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for b in books:
        sub = [t for t in closed_p if t["strategy"]==b["strategy"] and t["symbol"]==b["symbol"]]
        mm = metrics(sub)
        pfs = "—" if mm["pf"] is None else (f"{mm['pf']:.3f}" if mm["pf"] != math.inf else "inf")
        lines.append(
            f"| {b['strategy']} | {b['symbol']} | {b['status']} | {mm['n']} | "
            f"{'—' if mm['wr'] is None else f'{mm['wr']:.1f}'} | {pfs} | "
            f"{'—' if mm['exp_r'] is None else f'{mm['exp_r']:.3f}'} | {mm['pnl']:.2f} | "
            f"{float(b['max_dd_pct']):.2f} | {float(b['equity']):.2f} |"
        )
    lines.append("")
    lines.append("## Strateji korelasyonu")
    # daily pnl series per strategy
    by = defaultdict(lambda: defaultdict(float))
    for t in closed_p:
        if t["exit_ms"]:
            day = datetime.fromtimestamp(t["exit_ms"]/1000, tz=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d")
            by[t["strategy"]][day] += t["pnl"] or 0
    names = list(params["strategies"])
    if len(names) == 2:
        days = sorted(set(by[names[0]]) | set(by[names[1]]))
        s0 = [by[names[0]].get(d, 0.0) for d in days]
        s1 = [by[names[1]].get(d, 0.0) for d in days]
        r = corr(s0, s1) if len(days) >= 3 else None
        if r is None:
            lines.append("Günlük P/L korelasyonu için yetersiz ortak gün (en az 3). **Yetersiz örneklem.**")
        else:
            lines.append(f"Günlük net P/L korelasyonu ({names[0]} vs {names[1]}, {len(days)} gün): **{r:.3f}**.")
            if len(days) < 20:
                lines.append("Gün sayısı azdır; korelasyon belirsizdir.")
    lines.append("")
    lines.append("## Atlanan / gerçekleşmeyen sinyaller")
    skipped = [s for s in signals if s["status"] == "skipped"]
    pending = [s for s in signals if s["status"] == "pending"]
    lines.append(f"Atlanan: {len(skipped)}. Bekleyen (sonraki açılış yok): {len(pending)}.")
    from collections import Counter
    reasons = Counter(s["reason"] or "?" for s in skipped)
    if reasons:
        lines.append(", ".join(f"`{k}` × {v}" for k, v in reasons.most_common()))
    if pending:
        lines.append("Bekleyen örnekler: " + "; ".join(
            f"{s['strategy']} {s['symbol']} {s['side']} bar={fmt(s['signal_bar_open_ms'])}" for s in pending[:8]
        ))
    lines.append("")
    lines.append("## Veri kesintileri / geçersiz dönemler")
    lines.append(f"Kayıtlı boşluk/ geçersiz işaret: **{len(gaps)}**")
    for g in gaps[:20]:
        lines.append(f"- {g['symbol']} {g['tf']}: {fmt(g['from_ms'])} → {fmt(g['to_ms'])} ({g['reason']})")
    if len(gaps) > 20:
        lines.append(f"- … ve {len(gaps)-20} kayıt daha")
    if events:
        lines.append("")
        lines.append("## Uyarı / durdurma olayları")
        for e in events[:30]:
            lines.append(f"- {fmt(e['ts_ms'])} [{e['level']}] {e['kind']}: {e['message']}")
    lines.append("")
    lines.append("## Not")
    lines.append("Bu rapor bir kârlılık ilanı değildir. 9 aylık ileri izleme bitmeden ve yeterli örneklem toplanmadan "
                 "strateji başarılı veya başarısız sayılmaz. Parametreler otomatik değiştirilmez. "
                 "Maksimum sanal DD %15’e ulaşan kitap veya strateji durur; geçmiş silinmez.")
    lines.append("")
    text = "\n".join(lines) + "\n"
    outdir = Path(db_path).parent / "reports"
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"{kind}-{label}.md"
    out.write_text(text, encoding="utf-8")
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(description="VAROLLAB shadow weekly/monthly report")
    ap.add_argument("--weekly", action="store_true")
    ap.add_argument("--monthly", action="store_true")
    ap.add_argument("--db", default="/var/lib/varollab-shadow/shadow.db")
    args = ap.parse_args(argv)
    if not args.weekly and not args.monthly:
        ap.error("use --weekly and/or --monthly")
    db = Path(args.db)
    chunks = []
    if args.weekly:
        chunks.append(build_report(db, "weekly"))
    if args.monthly:
        chunks.append(build_report(db, "monthly"))
    print("\n\n".join(chunks))


if __name__ == "__main__":
    main()
