"use strict";

const canvas = document.getElementById("live-chart");
const status = document.getElementById("live-status");
let latest = null;
let lastSuccess = null;

function utcTime(seconds) {
    return new Date(seconds * 1000).toISOString().slice(11, 19);
}

function draw(data) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    const left = 54, right = width - 15, top = 20, bottom = height - 48;
    const x = t => left + (t - data.start) / (data.end - data.start) * (right - left);
    const y = s => bottom - s / 25 * (bottom - top);

    ctx.font = "12px system-ui, sans-serif";
    ctx.fillStyle = "#17212b";
    ctx.strokeStyle = "#d5dce2";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let speed = 0; speed <= 25; speed += 5) {
        ctx.beginPath();
        ctx.moveTo(left, y(speed));
        ctx.lineTo(right, y(speed));
        ctx.stroke();
        ctx.fillText(String(speed), left - 8, y(speed));
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (let t = Math.ceil(data.start / 300) * 300; t < data.end; t += 300) {
        ctx.beginPath();
        ctx.moveTo(x(t), top);
        ctx.lineTo(x(t), bottom);
        ctx.stroke();
        ctx.fillText(utcTime(t).slice(0, 5), x(t), bottom + 7);
    }
    ctx.fillText("Time (UTC)", (left + right) / 2, height - 16);
    ctx.save();
    ctx.translate(14, (top + bottom) / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textBaseline = "middle";
    ctx.fillText("Speed (m/s)", 0, 0);
    ctx.restore();

    ctx.save();
    ctx.beginPath();
    ctx.rect(left, top, right - left, bottom - top);
    ctx.clip();
    ctx.save();
    ctx.strokeStyle = "black";
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.moveTo(left, y(data.split_velocity));
    ctx.lineTo(right, y(data.split_velocity));
    ctx.stroke();
    ctx.restore();
    for (const [timestamp, speed, magnitude] of data.points) {
        const strength = Math.max(0, Math.min(1, (magnitude - 5) / 60));
        if (speed < data.split_velocity) {
            ctx.fillStyle = `rgb(${Math.round(255 * strength)}, ${Math.round(200 * (1 - strength))}, 220)`;
        } else {
            ctx.fillStyle = `rgb(${Math.round(110 + 145 * strength)}, ${Math.round(35 + 200 * strength)}, ${Math.round(150 - 100 * strength)})`;
        }
        ctx.beginPath();
        ctx.arc(x(timestamp), y(speed), 2.5, 0, 2 * Math.PI);
        ctx.fill();
    }
    ctx.restore();
}

async function refresh() {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 10000);
    try {
        const response = await fetch("/api/live", {cache: "no-store", signal: controller.signal});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (!Array.isArray(data.points) || !Number.isFinite(data.start) ||
            !Number.isFinite(data.end) || data.end <= data.start ||
            !Number.isFinite(data.split_velocity)) {
            throw new Error("Invalid response");
        }
        draw(data);
        latest = data;
        lastSuccess = data.end;
        status.textContent = data.points.length
            ? `${data.points.length} detections in the last 30 minutes. Updated ${utcTime(data.end)} UTC.`
            : `No detections in the last 30 minutes. Updated ${utcTime(data.end)} UTC.`;
    } catch (error) {
        status.textContent = `Live update failed (${error.message}). ` +
            (lastSuccess === null ? "No live data available." : `Chart is stale; last update ${utcTime(lastSuccess)} UTC.`);
    } finally {
        window.clearTimeout(timeout);
        window.setTimeout(refresh, 5000);
    }
}

window.addEventListener("resize", () => {
    if (latest) draw(latest);
});
refresh();
