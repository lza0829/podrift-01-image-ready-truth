import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Align() {
  const [data, setData] = useState(null);
  const load = () => api.align().then(setData);
  useEffect(() => { load(); }, []);
  if (!data) return null;
  return (
    <>
      <div className="hero">
        <h1>对读屏</h1>
        <p>
          启停结果、探针色、镜像就绪戳同屏投影。当前真源：{data["就绪真源"]}。
          成功单的目标镜像必须就是舱体当前镜像；未就绪被拒单允许目标与旧当前镜像不同，但两列会同时标明。
        </p>
        <button className="btn" onClick={load}>刷新对读</button>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>运行</th><th>探针</th><th>镜像格（当前 / 最新单目标）</th><th>最近启停</th></tr>
          </thead>
          <tbody>
            {data["舱体投影"].map((r) => (
              <tr key={r.id}>
                <td>{r.name}</td>
                <td>{r.run_state}</td>
                <td>{r.probe_color} · {r.fail_streak}</td>
                <td className="image-cell">{r.image_cell}</td>
                <td>{r.last_order_status || "—"} {r.last_order_note || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
