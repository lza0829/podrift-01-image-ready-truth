import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Images() {
  const [rows, setRows] = useState([]);
  const [detail, setDetail] = useState(null);
  const [detailId, setDetailId] = useState(null);

  const load = () => api.images().then(setRows);
  useEffect(() => { load(); }, []);

  const openStamp = async (id) => {
    setDetailId(id);
    setDetail(await api.readinessStamp(id));
  };

  const advance = async (id) => {
    await api.advancePull(id);
    await load();
    if (detailId === id) setDetail(await api.readinessStamp(id));
  };

  return (
    <>
      <div className="hero">
        <h1>镜像轨</h1>
        <p>
          唯一就绪真源是物化就绪戳 <code>ready_at</code>。启停、舱体镜像列与对读屏都跟此戳；
          层进度只作过程展示，事件痕只作附件。
        </p>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>ID</th><th>镜像</th><th>标签</th><th>状态</th><th>层</th><th>就绪戳（点开对账）</th><th></th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td>
                <td>{r.name}</td>
                <td>{r.tag}</td>
                <td><span className={`tag ${r.ready ? "ok" : "warn"}`}>{r.pull_state}</span></td>
                <td>{r.layers_done}/{r.layers_total}</td>
                <td>
                  <button
                    className={`stamp-link ${r.ready ? "ready" : "not-ready"}`}
                    onClick={() => openStamp(r.id)}
                    title="点开就绪戳，对照启停单、舱体与对读屏"
                  >
                    {r.ready_at || "就绪戳未落成"}
                  </button>
                </td>
                <td>
                  {!r.ready && (
                    <button className="btn" onClick={() => advance(r.id)}>推进拉取</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {detail && (
        <div className="modal-mask" onClick={() => setDetail(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <h2>就绪戳对账 · #{detail.image.id} {detail.image.name}:{detail.image.tag}</h2>
              <button className="btn" onClick={() => setDetail(null)}>关闭</button>
            </div>
            <p className="muted">{detail["就绪真源"]}：{detail.rule}</p>
            <div className="grid-two">
              <section>
                <h3>真源戳</h3>
                <p className="mono">{detail.ready_at || "NULL（未就绪）"}</p>
                <h3>当前舱体镜像列</h3>
                <table>
                  <thead><tr><th>舱</th><th>运行</th><th>镜像 ID</th></tr></thead>
                  <tbody>
                    {detail.current_pods.map((p) => (
                      <tr key={p.id}><td>{p.name}</td><td>{p.run_state}</td><td>#{p.image_id}</td></tr>
                    ))}
                    {detail.current_pods.length === 0 && <tr><td colSpan="3">暂无舱体以此镜像为当前镜像</td></tr>}
                  </tbody>
                </table>
              </section>
              <section>
                <h3>启停单目标镜像</h3>
                <table>
                  <thead><tr><th>单</th><th>舱</th><th>动作</th><th>状态</th></tr></thead>
                  <tbody>
                    {detail.target_orders.map((o) => (
                      <tr key={o.id}>
                        <td>#{o.id}</td><td>{o.pod_name || o.pod_id}</td><td>{o.action}</td>
                        <td><span className={`tag ${o.status === "已完成" ? "ok" : o.status === "失败" ? "bad" : "warn"}`}>{o.status} {o.note}</span></td>
                      </tr>
                    ))}
                    {detail.target_orders.length === 0 && <tr><td colSpan="4">暂无目标单</td></tr>}
                  </tbody>
                </table>
                <h3>事件附件</h3>
                <ul className="event-list">
                  {detail.event_attachments.map((e) => (
                    <li key={e.id}><span className="muted">{e.at}</span> {e.detail}</li>
                  ))}
                </ul>
              </section>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
