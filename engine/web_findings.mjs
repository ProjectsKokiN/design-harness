// 画面の検査が見つけた指摘を、1件ずつ $HARNESS_STAGE_FINDINGS に書く（#208）。書き方は tools/_findings.py と同じ。単体では動かない
import { appendFileSync } from 'node:fs';

// 検査用のサーバーのポートは回すたびに違うので、目印と説明から外す
const line = (v, n) => String(v ?? '').replace(/https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?/g, '').replace(/\s+/g, ' ').trim().slice(0, n);

// **目印に実測の値（detail）は入れない。**同じ所の値だけが変わったものは、前からの指摘として数え、比べる側が値の違いを添える
export function findings(results) {
  const out = [];
  for (const r of results.filter(r => r.status === 'failed')) {
    const what = r.target ?? r.selector ?? r.detail ?? r.why;
    const key = [r.browser, r.name, r.url, r.viewport, r.check ?? r.kind, r.check ? r.kind : '', r.phase, r.check === 'contrast' ? r.detail : what].map(v => line(v, 240)).filter(Boolean).join(' | ');
    for (let i = 0; i < Math.max(1, r.count ?? 1); i++) out.push(`finding\t${line(key, 500)}\t${line(r.detail ?? r.why ?? what, 300)}\n`);
  }
  const left = results.filter(r => r.status === 'unverified');
  if (left.length || !results.length) out.push(`partial\t測れなかった物があります（${left.length} 件）: ${line(left[0]?.why, 200)}\n`);
  return out;
}

export function tell(results) {
  // 段が直に起こしたときだけ書く（tools/_findings.py の PARENT）
  const path = process.env.HARNESS_STAGE_FINDINGS, [, pid, own] = /^(\d+) (.*)$/s.exec(process.env.HARNESS_STAGE_PARENT ?? '') ?? [];
  if (path && (own !== path || pid === String(process.ppid))) appendFileSync(process.env.HARNESS_STAGE_FINDINGS, findings(results).join(''));
}
