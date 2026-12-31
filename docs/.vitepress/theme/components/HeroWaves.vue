<template>
  <figure class="waves">
    <svg
      viewBox="0 0 520 330"
      role="img"
      aria-labelledby="waves-title"
      xmlns="http://www.w3.org/2000/svg"
    >
      <title id="waves-title">
        Five resource groups run in three waves: network and dns first, then database and
        cluster, which import from network, then app, which imports from database and cluster.
      </title>

      <!-- waves: columns running one after the other -->
      <g class="wave-label">
        <text x="76" y="28">wave 1</text>
        <text x="260" y="28">wave 2</text>
        <text x="444" y="28">wave 3</text>
      </g>
      <g class="wave-rule">
        <line x1="168" y1="14" x2="168" y2="316" />
        <line x1="352" y1="14" x2="352" y2="316" />
      </g>

      <!-- imports: outputs feeding the next groups -->
      <g class="import">
        <path d="M136 104 C168 104 168 104 200 104" />
        <path d="M136 104 C176 104 160 232 200 232" />
        <path d="M320 104 C360 104 344 168 384 168" />
        <path d="M320 232 C360 232 344 168 384 168" />
      </g>

      <!-- resource groups -->
      <g class="group first">
        <rect x="16" y="76" width="120" height="56" rx="10" />
        <text x="76" y="109">network</text>
      </g>
      <g class="group first">
        <rect x="16" y="204" width="120" height="56" rx="10" />
        <text x="76" y="237">dns</text>
      </g>
      <g class="group second">
        <rect x="200" y="76" width="120" height="56" rx="10" />
        <text x="260" y="109">database</text>
      </g>
      <g class="group second">
        <rect x="200" y="204" width="120" height="56" rx="10" />
        <text x="260" y="237">cluster</text>
      </g>
      <g class="group third">
        <rect x="384" y="140" width="120" height="56" rx="10" />
        <text x="444" y="173">app</text>
      </g>
    </svg>
  </figure>
</template>

<style scoped>
.waves {
  width: 100%;
  max-width: 520px;
  margin: 0;
}

svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}

text {
  font-family: var(--vp-font-family-mono);
  font-size: 15px;
  text-anchor: middle;
  fill: var(--vp-c-text-1);
}

.wave-label text {
  font-size: 13px;
  fill: var(--vp-c-text-3);
}

.wave-rule line {
  stroke: var(--tn-line);
  stroke-width: 1.5;
  stroke-dasharray: 3 6;
}

.import path {
  fill: none;
  stroke: var(--tn-import);
  stroke-width: 2.5;
  stroke-dasharray: 7 7;
  animation: flow 1s linear infinite;
}

.group rect {
  fill: var(--vp-c-bg);
  stroke: var(--tn-ink-line);
  stroke-width: 1.5;
  animation: run 6s ease-in-out infinite;
}

.second rect {
  animation-delay: 1.5s;
}

.third rect {
  animation-delay: 3s;
}

@keyframes flow {
  to {
    stroke-dashoffset: -14;
  }
}

@keyframes run {
  0%,
  30%,
  100% {
    fill: var(--vp-c-bg);
    stroke: var(--tn-ink-line);
  }
  8%,
  22% {
    fill: var(--tn-run-soft);
    stroke: var(--tn-run);
  }
}

@media (prefers-reduced-motion: reduce) {
  .import path,
  .group rect {
    animation: none;
  }
}
</style>
