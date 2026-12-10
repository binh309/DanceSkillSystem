from __future__ import annotations

import html
import json
import zipfile
from pathlib import Path
from typing import Any

from app.models.schemas import JobResponse, JobType, Pose3DArtifact, TimelinePoint


def _build_timeline_svg(timeline: list[TimelinePoint]) -> str:
    if not timeline:
        return '<p class="muted">No timeline samples available for this job.</p>'

    width = 760
    height = 200
    pad_left = 44
    pad_right = 20
    pad_top = 16
    pad_bottom = 28
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    max_ms = max((pt.timeMs for pt in timeline), default=1) or 1
    points: list[str] = []
    dots: list[str] = []
    for pt in timeline:
        x = pad_left + (pt.timeMs / max_ms) * plot_w
        y = pad_top + (1.0 - max(0.0, min(100.0, pt.score)) / 100.0) * plot_h
        points.append(f"{x:.1f},{y:.1f}")
        title = html.escape(
            f"t={pt.timeMs / 1000:.1f}s | score={pt.score:.1f}"
            + (f" | worst={pt.worstJoint}" if pt.worstJoint else "")
        )
        dots.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#2563eb">'
            f"<title>{title}</title></circle>"
        )

    grid_lines = []
    for pct in (0, 25, 50, 75, 100):
        y = pad_top + (1.0 - pct / 100.0) * plot_h
        grid_lines.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width - pad_right}" y2="{y:.1f}" '
            f'stroke="#e2e8f0" stroke-width="1" />'
            f'<text x="{pad_left - 8}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#64748b">{pct}</text>'
        )

    polyline = " ".join(points)
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Score timeline chart" style="width:100%;max-width:{width}px;height:auto;">'
        + "".join(grid_lines)
        + f'<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{polyline}" />'
        + "".join(dots)
        + f'<text x="{pad_left}" y="{height - 6}" font-size="11" fill="#64748b">0.0s</text>'
        + f'<text x="{width - pad_right}" y="{height - 6}" text-anchor="end" '
        f'font-size="11" fill="#64748b">{max_ms / 1000:.1f}s</text>'
        + "</svg>"
    )


def render_self_contained_html(
    *,
    job: JobResponse,
    metadata: dict[str, str],
    pose3d: Pose3DArtifact,
    scoring_config: dict[str, Any],
) -> str:
    """Render an offline-safe, XSS-escaped self-contained HTML report."""
    title_raw = metadata.get("exerciseTitle") or f"Dance Skill Report ({job.jobType.value})"
    title = html.escape(title_raw)
    author = html.escape(metadata.get("authorName") or "N/A")
    post_id = html.escape(metadata.get("postId") or "N/A")
    course_id = html.escape(metadata.get("courseId") or "N/A")
    exercise_id = html.escape(metadata.get("exerciseId") or "N/A")
    job_id = html.escape(job.jobId)
    job_type = html.escape(job.jobType.value)
    completed_at = html.escape(job.completedAt or "")

    score_block = (
        f'<div class="score-badge">{job.score:.1f}<span>/100</span></div>'
        if job.score is not None
        else '<div class="score-badge ref">REFERENCE</div>'
    )
    summary_html = (
        f'<p class="summary">{html.escape(job.summaryComment)}</p>'
        if job.summaryComment
        else '<p class="summary muted">Normalized canonical 3D pose extracted and ready for grading.</p>'
    )

    if job.mistakes:
        rows = []
        for m in job.mistakes:
            sev = html.escape(m.severity.value)
            rows.append(
                "<tr>"
                f"<td><span class=\"pill sev-{sev}\">{sev.upper()}</span></td>"
                f"<td><code>{html.escape(m.joint)}</code></td>"
                f"<td>{m.startMs / 1000:.2f}s &ndash; {m.endMs / 1000:.2f}s</td>"
                f"<td>{m.deviation:.1f} {html.escape(m.unit.value)}</td>"
                f"<td>{html.escape(m.message)}</td>"
                "</tr>"
            )
        mistakes_section = (
            "<table><thead><tr>"
            "<th>Severity</th><th>Joint</th><th>Window</th><th>Deviation</th><th>Details</th>"
            "</tr></thead><tbody>"
            + "".join(rows)
            + "</tbody></table>"
        )
    elif job.jobType == JobType.GRADING:
        mistakes_section = '<p class="muted">No significant movement mistakes detected.</p>'
    else:
        mistakes_section = '<p class="muted">Reference extraction job does not produce grading mistakes.</p>'

    timeline_svg = _build_timeline_svg(job.timeline)
    pose_summary = (
        f"Skeleton: <strong>{html.escape(pose3d.skeleton)}</strong> | "
        f"Type: <strong>{html.escape(pose3d.poseType.value)}</strong> | "
        f"View: <strong>{html.escape(pose3d.sourceView.value)}</strong> | "
        f"Frames: <strong>{len(pose3d.frames)}</strong> @ "
        f"<strong>{pose3d.fps:.1f} fps</strong> ({pose3d.durationMs / 1000:.2f}s)"
    )
    config_pretty = html.escape(json.dumps(scoring_config, indent=2, ensure_ascii=False))

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title} — Dance Skill Report</title>
  <style>
    :root {{
      --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #64748b;
      --border: #e2e8f0; --primary: #2563eb;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 24px; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5;
    }}
    .container {{ max-width: 900px; margin: 0 auto; display: grid; gap: 18px; }}
    .card {{
      background: var(--card); border: 1px solid var(--border);
      border-radius: 12px; padding: 20px; box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
    }}
    .header {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }}
    h1 {{ margin: 0 0 6px; font-size: 1.45rem; }}
    h2 {{ margin: 0 0 12px; font-size: 1.1rem; }}
    .muted {{ color: var(--muted); font-size: 0.92rem; }}
    .meta-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 8px 16px; margin-top: 12px; font-size: 0.9rem;
    }}
    .score-badge {{
      background: #eff6ff; color: var(--primary); border: 2px solid #bfdbfe;
      border-radius: 12px; padding: 10px 18px; font-size: 1.9rem; font-weight: 700;
    }}
    .score-badge span {{ font-size: 1rem; font-weight: 500; color: var(--muted); }}
    .score-badge.ref {{ font-size: 1rem; letter-spacing: 0.06em; }}
    .summary {{ margin: 12px 0 0; font-size: 1rem; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.92rem; }}
    th, td {{ text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); }}
    th {{ color: var(--muted); font-weight: 600; font-size: 0.82rem; text-transform: uppercase; }}
    .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 700; }}
    .sev-low {{ background: #fef9c3; color: #854d0e; }}
    .sev-medium {{ background: #ffedd5; color: #9a3412; }}
    .sev-high {{ background: #fee2e2; color: #991b1b; }}
    pre {{
      background: #f1f5f9; padding: 12px; border-radius: 8px;
      overflow-x: auto; font-size: 0.82rem; margin: 0;
    }}
  </style>
</head>
<body>
  <main class="container">
    <section class="card">
      <div class="header">
        <div>
          <h1>{title}</h1>
          <div class="muted">Job <code>{job_id}</code> &middot; Type: <strong>{job_type}</strong> &middot; Completed: {completed_at}</div>
        </div>
        {score_block}
      </div>
      {summary_html}
      <div class="meta-grid">
        <div><span class="muted">Author:</span> <strong>{author}</strong></div>
        <div><span class="muted">Post ID:</span> <code>{post_id}</code></div>
        <div><span class="muted">Course ID:</span> <code>{course_id}</code></div>
        <div><span class="muted">Exercise ID:</span> <code>{exercise_id}</code></div>
      </div>
    </section>

    <section class="card">
      <h2>Score Timeline</h2>
      {timeline_svg}
    </section>

    <section class="card">
      <h2>Detected Mistakes</h2>
      {mistakes_section}
    </section>

    <section class="card">
      <h2>Canonical Pose &amp; Scoring Configuration</h2>
      <p class="muted">{pose_summary}</p>
      <pre>{config_pretty}</pre>
    </section>
  </main>
</body>
</html>
"""


def write_job_artifacts(
    *,
    artifact_dir: Path,
    job: JobResponse,
    metadata: dict[str, str],
    pose3d: Pose3DArtifact,
    scoring_config: dict[str, Any],
    generate_report: bool,
) -> None:
    """Write pose3d.json, and when enabled report.html + report.zip."""
    artifact_dir.mkdir(parents=True, exist_ok=True)
    pose_path = artifact_dir / "pose3d.json"
    pose_json = json.dumps(pose3d.model_dump(mode="json"), indent=2, ensure_ascii=False)
    pose_path.write_text(pose_json, encoding="utf-8")

    if not generate_report:
        return

    html_content = render_self_contained_html(
        job=job,
        metadata=metadata,
        pose3d=pose3d,
        scoring_config=scoring_config,
    )
    html_path = artifact_dir / "report.html"
    html_path.write_text(html_content, encoding="utf-8")

    result_payload = {
        **job.model_dump(mode="json"),
        "metadata": metadata,
        "scoringConfig": scoring_config,
    }
    result_json = json.dumps(result_payload, indent=2, ensure_ascii=False)

    zip_path = artifact_dir / "report.zip"
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("report.html", html_content.encode("utf-8"))
        zf.writestr("result.json", result_json.encode("utf-8"))
        zf.writestr("pose3d.json", pose_json.encode("utf-8"))
