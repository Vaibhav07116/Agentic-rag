import { useEffect, useRef } from "react";

/**
 * A subtle gravity mesh behind the app.
 *
 * The grid is drawn on a canvas rather than with CSS because a CSS background
 * cannot deform. Each intersection is pulled toward the pointer with a smooth
 * falloff, so the mesh bends like a light well and springs back when the cursor
 * leaves.
 *
 * It is intentionally cheap: ~500 points at a 56px pitch, two paths per frame,
 * 60fps only while the pointer is moving, and nothing at all under
 * `prefers-reduced-motion`. It never receives pointer events, so it cannot
 * block the UI.
 */
export default function GravityGrid() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const surface = canvasRef.current;
    if (!surface) return;
    const context = surface.getContext("2d");
    if (!context) return;

    // Local aliases keep the non-null types inside the hoisted helpers below;
    // TypeScript drops the narrowing from the guards at function boundaries.
    const cv = surface;
    const cx = context;

    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const SPACING = 56;
    const RADIUS = 220;
    const PULL = 34;
    const EASE = 0.12;

    type Point = {
      x: number;
      y: number;
      dx: number;
      dy: number;
      tx: number;
      ty: number;
    };

    let width = 0;
    let height = 0;
    let cols = 0;
    let rows = 0;
    let points: Point[] = [];
    let frame = 0;
    let running = false;
    const pointer = { x: -10_000, y: -10_000, active: false };

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      cv.width = Math.floor(width * dpr);
      cv.height = Math.floor(height * dpr);
      cv.style.width = `${width}px`;
      cv.style.height = `${height}px`;
      cx.setTransform(dpr, 0, 0, dpr, 0, 0);

      cols = Math.ceil(width / SPACING) + 1;
      rows = Math.ceil(height / SPACING) + 1;
      points = [];
      for (let row = 0; row < rows; row += 1) {
        for (let col = 0; col < cols; col += 1) {
          points.push({
            x: col * SPACING,
            y: row * SPACING,
            dx: 0,
            dy: 0,
            tx: 0,
            ty: 0,
          });
        }
      }
      draw();
    }

    function updateTargets() {
      for (const point of points) {
        if (!pointer.active) {
          point.tx = 0;
          point.ty = 0;
          continue;
        }
        const vx = pointer.x - point.x;
        const vy = pointer.y - point.y;
        const distance = Math.hypot(vx, vy);
        if (distance > RADIUS || distance < 0.001) {
          point.tx = 0;
          point.ty = 0;
          continue;
        }
        // Quadratic falloff: strongest at the cursor, zero at the rim.
        const pull = PULL * (1 - distance / RADIUS) ** 2;
        point.tx = (vx / distance) * pull;
        point.ty = (vy / distance) * pull;
      }
    }

    function draw() {
      cx.clearRect(0, 0, width, height);

      // A soft light well at the pointer. Cheap: one radial fill, no blur.
      if (pointer.active) {
        const glow = cx.createRadialGradient(
          pointer.x,
          pointer.y,
          0,
          pointer.x,
          pointer.y,
          180,
        );
        glow.addColorStop(0, "rgba(255,255,255,0.05)");
        glow.addColorStop(1, "rgba(255,255,255,0)");
        cx.fillStyle = glow;
        cx.fillRect(pointer.x - 180, pointer.y - 180, 360, 360);
      }

      cx.lineWidth = 1;
      cx.strokeStyle = "rgba(255,255,255,0.04)";

      // Horizontal lines, drawn through every displaced intersection.
      for (let row = 0; row < rows; row += 1) {
        cx.beginPath();
        for (let col = 0; col < cols; col += 1) {
          const point = points[row * cols + col];
          const x = point.x + point.dx;
          const y = point.y + point.dy;
          if (col === 0) cx.moveTo(x, y);
          else cx.lineTo(x, y);
        }
        cx.stroke();
      }

      // Vertical lines.
      for (let col = 0; col < cols; col += 1) {
        cx.beginPath();
        for (let row = 0; row < rows; row += 1) {
          const point = points[row * cols + col];
          const x = point.x + point.dx;
          const y = point.y + point.dy;
          if (row === 0) cx.moveTo(x, y);
          else cx.lineTo(x, y);
        }
        cx.stroke();
      }

      // Intersections near the pointer brighten slightly.
      if (pointer.active) {
        for (const point of points) {
          const x = point.x + point.dx;
          const y = point.y + point.dy;
          const distance = Math.hypot(pointer.x - x, pointer.y - y);
          if (distance > RADIUS * 0.65) continue;
          const alpha = (1 - distance / (RADIUS * 0.65)) * 0.16;
          cx.fillStyle = `rgba(255,255,255,${alpha})`;
          cx.beginPath();
          cx.arc(x, y, 1.1, 0, Math.PI * 2);
          cx.fill();
        }
      }
    }

    function step() {
      let moving = false;
      for (const point of points) {
        const nextX = point.dx + (point.tx - point.dx) * EASE;
        const nextY = point.dy + (point.ty - point.dy) * EASE;
        if (Math.abs(nextX - point.dx) > 0.01 || Math.abs(nextY - point.dy) > 0.01) {
          moving = true;
        }
        point.dx = nextX;
        point.dy = nextY;
      }
      draw();
      if (moving) {
        frame = requestAnimationFrame(step);
      } else {
        running = false;
      }
    }

    function start() {
      if (running) return;
      running = true;
      frame = requestAnimationFrame(step);
    }

    function onPointerMove(event: PointerEvent) {
      pointer.x = event.clientX;
      pointer.y = event.clientY;
      pointer.active = true;
      updateTargets();
      start();
    }

    function onPointerLeave() {
      pointer.active = false;
      updateTargets();
      start();
    }

    function onVisibility() {
      if (document.hidden) {
        cancelAnimationFrame(frame);
        running = false;
      } else {
        updateTargets();
        start();
      }
    }

    resize();
    window.addEventListener("resize", resize);

    if (!reduced) {
      window.addEventListener("pointermove", onPointerMove, { passive: true });
      window.addEventListener("pointerup", onPointerLeave);
      window.addEventListener("pointercancel", onPointerLeave);
      window.addEventListener("blur", onPointerLeave);
      document.documentElement.addEventListener("pointerleave", onPointerLeave);
      document.addEventListener("visibilitychange", onVisibility);
    }

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerLeave);
      window.removeEventListener("pointercancel", onPointerLeave);
      window.removeEventListener("blur", onPointerLeave);
      document.documentElement.removeEventListener("pointerleave", onPointerLeave);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden
      className="pointer-events-none fixed inset-0 z-0"
    />
  );
}
