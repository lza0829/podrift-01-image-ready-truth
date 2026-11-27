import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Orders() {
  const [pods, setPods] = useState([]);
  const [images, setImages] = useState([]);
  const [orders, setOrders] = useState([]);
  const [targetByPod, setTargetByPod] = useState({});

  const load = () => Promise.all([api.pods(), api.orders(), api.images()]).then(([p, o, i]) => {
    setPods(p);
    setOrders(o);
    setImages(i);
    setTargetByPod((prev) => {
      const next = { ...prev };
      p.forEach((pod) => {
        if (next[pod.id] === undefined) next[pod.id] = pod.image_id || "";
      });
      return next;
    });
  });
  useEffect(() => { load(); }, []);

  const act = (podId, action) => {
    const target = targetByPod[podId];
    const payload = { pod_id: podId, action };
    if (action === "启动" && target !== "" && target !== undefined) {
      payload.target_image_id = Number(target);
    }
    return api.createOrder(payload).then(load);
  };

  return (
    <>
      <div className="hero">
        <h1>启停单</h1>
        <p>对选定舱体开启动或停止。启动目标以镜像轨物化就绪戳为准；未就绪或配额不足时整笔失败。</p>
      </div>
      <div className="panel">
        <div className="order-controls">
          {pods.map((p) => (
            <div key={p.id} className="order-control">
              <strong>{p.name}</strong>
              <select
                value={targetByPod[p.id] ?? p.image_id ?? ""}
                onChange={(e) => setTargetByPod((m) => ({ ...m, [p.id]: e.target.value }))}
              >
                <option value="" disabled>选择目标镜像</option>
                {images.map((img) => (
                  <option key={img.id} value={img.id}>
                    #{img.id} {img.name}:{img.tag} {img.ready ? "· 已就绪" : "· 未就绪"}
                  </option>
                ))}
              </select>
              <button className="btn" onClick={() => act(p.id, "启动")}>启动</button>
              <button className="btn" onClick={() => act(p.id, "停止")}>停止</button>
            </div>
          ))}
        </div>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>ID</th><th>舱</th><th>动作</th><th>目标镜像</th><th>状态</th><th>说明</th><th>时间</th></tr>
          </thead>
          <tbody>
            {orders.map((o) => (
              <tr key={o.id}>
                <td>{o.id}</td>
                <td>{o.pod_name || o.pod_id}</td>
                <td>{o.action}</td>
                <td>
                  {o.target_image_id
                    ? `#${o.target_image_id} ${o.target_image_name || ""}:${o.target_image_tag || ""}`
                    : "—"}
                  {o.target_ready_at ? <div className="muted tiny">{o.target_ready_at}</div> : null}
                </td>
                <td><span className={`tag ${o.status === "已完成" ? "ok" : o.status === "失败" ? "bad" : "warn"}`}>{o.status}</span></td>
                <td>{o.note}</td>
                <td>{o.created_at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
