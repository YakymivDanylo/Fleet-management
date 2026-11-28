"""Lab 10: CloudWatch metrics, alarms and load scenarios against the lab 9 stack."""

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import requests  # noqa: E402

NS = "Lab10/App"
LB = "http://localhost:8080"
OUT = Path(__file__).resolve().parents[1] / "docs" / "lab10" / "evidence"
PERIOD = 10
PHASES = [  # name, seconds, error_rate, delay_ms
    ("baseline", 60, 0.0, 0),
    ("errors", 75, 0.5, 0),
    ("latency", 75, 0.0, 600),
    ("recovery", 75, 0.0, 0),
]
cw = boto3.client(
    "cloudwatch",
    endpoint_url="http://localhost:4566",
    region_name="us-east-1",
    aws_access_key_id="test",
    aws_secret_access_key="test",
)


def log(msg: str) -> None:
    print(msg, flush=True)


def set_chaos(error_rate: float, delay_ms: int) -> None:
    for port in (8081, 8082, 8083):
        requests.post(
            f"http://localhost:{port}/chaos",
            params={"error_rate": error_rate, "delay_ms": delay_ms},
            timeout=5,
        )


def load_worker(stop: threading.Event, rate_per_worker: float) -> None:
    while not stop.is_set():
        try:
            requests.get(LB + "/items", timeout=10)
        except requests.RequestException:
            pass
        stop.wait(1 / rate_per_worker)


def create_alarms() -> None:
    common = {
        "Namespace": NS,
        "Period": PERIOD,
        "EvaluationPeriods": 1,
        "TreatMissingData": "notBreaching",
    }
    cw.put_metric_alarm(
        AlarmName="lab10-high-errors",
        AlarmDescription="More than 25 failed requests in 10 s (all instances)",
        MetricName="Errors",
        Statistic="Sum",
        Threshold=25,
        ComparisonOperator="GreaterThanThreshold",
        **common,
    )
    cw.put_metric_alarm(
        AlarmName="lab10-high-latency",
        AlarmDescription="Average latency above 300 ms",
        MetricName="Latency",
        Statistic="Average",
        Threshold=300,
        ComparisonOperator="GreaterThanThreshold",
        **common,
    )


def alarm_states() -> dict[str, str]:
    alarms = cw.describe_alarms(AlarmNamePrefix="lab10-")["MetricAlarms"]
    return {a["AlarmName"]: a["StateValue"] for a in alarms}


def run_scenarios() -> tuple[list[dict], list[dict]]:
    stop = threading.Event()
    workers = [threading.Thread(target=load_worker, args=(stop, 5)) for _ in range(6)]
    for w in workers:
        w.start()
    phases, transitions, last = [], [], {}
    try:
        for name, seconds, err, delay in PHASES:
            set_chaos(err, delay)
            start = datetime.now(UTC)
            log(f"== phase {name}: error_rate={err} delay_ms={delay} for {seconds}s")
            end = time.time() + seconds
            while time.time() < end:
                states = alarm_states()
                for alarm, state in states.items():
                    if last.get(alarm) != state:
                        transitions.append(
                            {
                                "t": datetime.now(UTC).isoformat(),
                                "alarm": alarm,
                                "from": last.get(alarm),
                                "to": state,
                                "phase": name,
                            }
                        )
                        log(f"   {alarm}: {last.get(alarm)} -> {state}")
                last = states
                time.sleep(2)
            phases.append({"name": name, "start": start, "end": datetime.now(UTC)})
    finally:
        stop.set()
        for w in workers:
            w.join()
        set_chaos(0.0, 0)
    return phases, transitions


def query(start: datetime, end: datetime) -> dict[str, list[tuple[datetime, float]]]:
    def metric(id_: str, name: str, stat: str) -> dict:
        return {
            "Id": id_,
            "MetricStat": {
                "Metric": {"Namespace": NS, "MetricName": name},
                "Period": PERIOD,
                "Stat": stat,
            },
        }

    resp = cw.get_metric_data(
        MetricDataQueries=[
            metric("req", "Requests", "Sum"),
            metric("err", "Errors", "Sum"),
            metric("lat", "Latency", "Average"),
        ],
        StartTime=start - timedelta(seconds=PERIOD),
        EndTime=end + timedelta(seconds=PERIOD),
        ScanBy="TimestampAscending",
    )
    return {
        r["Id"]: sorted(zip(r["Timestamps"], r["Values"], strict=True))
        for r in resp["MetricDataResults"]
    }


def align(moment: datetime, up: bool) -> datetime:
    floor = moment.replace(second=moment.second // PERIOD * PERIOD, microsecond=0)
    return floor + timedelta(seconds=PERIOD) if up and floor < moment else floor


def summarize(phases: list[dict], data: dict) -> list[dict]:
    rows = []
    for p in phases:
        # keep only whole 10 s buckets that lie completely inside the phase
        lo = align(p["start"], up=True)
        hi = align(p["end"], up=False)

        def within(series, lo=lo, hi=hi):
            return [v for t, v in series if lo <= t and t + timedelta(seconds=PERIOD) <= hi]

        req, err, lat = (within(data[k]) for k in ("req", "err", "lat"))
        total = sum(req)
        rows.append(
            {
                "phase": p["name"],
                "requests": int(total),
                "errors": int(sum(err)),
                "error_rate_pct": round(100 * sum(err) / total, 1) if total else 0.0,
                "avg_latency_ms": round(sum(lat) / len(lat), 1) if lat else 0.0,
            }
        )
    return rows


def plot(phases: list[dict], data: dict, transitions: list[dict]) -> None:
    ts = [t for t, _ in data["req"]]
    req = [v for _, v in data["req"]]
    err_by_t = dict(data["err"])
    rate = [100 * err_by_t.get(t, 0) / r if r else 0 for t, r in zip(ts, req, strict=True)]
    fig, axes = plt.subplots(3, 1, figsize=(11, 9), sharex=True)
    series = [
        (axes[0], req, "Requests per 10 s", "#2a7"),
        (axes[1], rate, "Error rate, %", "#c33"),
        (axes[2], [v for _, v in data["lat"]], "Average latency, ms", "#37c"),
    ]
    for ax, ys, title, color in series:
        x = ts if len(ys) == len(ts) else [t for t, _ in data["lat"]]
        ax.plot(x, ys, color=color, marker="o", ms=3)
        ax.set_title(title, loc="left")
        ax.grid(alpha=0.3)
        for p in phases:
            ax.axvline(p["start"], color="gray", ls="--", lw=0.8)
    for p in phases:
        axes[0].text(p["start"], axes[0].get_ylim()[1], " " + p["name"], va="top", fontsize=9)
    axes[2].axhline(300, color="orange", ls=":", label="alarm threshold 300 ms")
    axes[2].legend()
    for tr in transitions:
        if tr["from"] is not None:
            when = datetime.fromisoformat(tr["t"])
            axes[2].annotate(
                f"{tr['alarm'].removeprefix('lab10-')} -> {tr['to']}",
                (when, 0),
                rotation=90,
                fontsize=7,
                va="bottom",
            )
    fig.tight_layout()
    fig.savefig(OUT / "lab10_metrics.png", dpi=110)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    create_alarms()
    log(f"initial alarm states: {alarm_states()}")
    phases, transitions = run_scenarios()
    time.sleep(8)  # wait for the last flush
    data = query(phases[0]["start"], phases[-1]["end"])
    rows = summarize(phases, data)
    log("\nphase summary (GetMetricData, period 10 s):")
    for r in rows:
        log(f"  {r}")
    log("\nalarm transitions:")
    for t in transitions:
        log(f"  {t['t']}  {t['alarm']}: {t['from']} -> {t['to']}  (during {t['phase']})")
    plot(phases, data, transitions)
    (OUT / "summary.json").write_text(
        json.dumps({"summary": rows, "transitions": transitions}, indent=1)
    )
    log("\nDescribeAlarmHistory (StateUpdate):")
    for alarm in ("lab10-high-errors", "lab10-high-latency"):
        items = cw.describe_alarm_history(AlarmName=alarm, HistoryItemType="StateUpdate")
        for item in reversed(items["AlarmHistoryItems"]):
            log(f"  {alarm}: {item['HistorySummary']}")


if __name__ == "__main__":
    main()
