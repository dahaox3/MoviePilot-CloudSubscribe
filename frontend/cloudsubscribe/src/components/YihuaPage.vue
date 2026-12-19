<template>
  <section class="yh-board">
    <header class="yh-top">
      <div class="yh-row">
        <span class="yh-flower" aria-hidden="true">
          <svg viewBox="0 0 48 48" width="33" height="33" fill="none" stroke="currentColor" stroke-width="2.2">
            <ellipse
              v-for="i in 6"
              :key="i"
              cx="24"
              cy="13"
              rx="6.5"
              ry="10"
              :transform="'rotate(' + i * 60 + ' 24 24)'" />
            <circle cx="24" cy="24" r="4" fill="currentColor" />
          </svg>
        </span>
        <div>
          <h2>移花宫</h2>
          <span class="yh-muted">网盘订阅助手 · 确认后提交</span>
        </div>
      </div>
      <div class="yh-row">
        <button
          class="yh-tag yh-switch"
          role="switch"
          :aria-checked="auto"
          :disabled="!ready || saving"
          @click="toggle">
          <i></i>
          自动搜索{{ auto ? "已开" : "已关" }}
        </button>
        <button v-if="!navKey" class="yh-btn" @click="emit('close')">关闭</button>
      </div>
    </header>
    <p class="yh-muted yh-intro">
      {{ auto ? "新增订阅自动搜索，每 6 小时补搜一次。" : "已暂停自动搜索，仍可手动补搜。" }}
      只显示标题标明中文字幕的版本，按文件从大到小排列。确认后才提交到 115。
    </p>
    <div v-if="error" class="yh-notice" role="alert">
      {{ error }}
      <button class="yh-link" @click="load">刷新</button>
    </div>
    <div v-if="notice" class="yh-success" role="status">{{ notice }}</div>
    <div v-if="!ready && !error" class="yh-empty">正在读取 MP 订阅…</div>
    <template v-if="ready">
      <div class="yh-subhead">
        <h3>
          进行中的订阅
          <small>{{ active.length }}</small>
        </h3>
        <button class="yh-link" @click="load">刷新列表</button>
      </div>
      <div v-if="!active.length" class="yh-empty">
        <strong>还没有可搜索的订阅</strong>
        <p>去 MP 添加一部电影或剧集，候选版本会显示在这里。</p>
      </div>
      <article v-for="row in rows" :key="row.id" class="yh-card" :class="{ 'yh-example': !row.id }">
        <div class="yh-top">
          <div class="yh-name">
            <div class="yh-kicker">
              {{ row.id ? (row.season != null ? "剧集 · 第 " + row.season + " 季" : "电影") : "渠道测试 · 仅预览" }}
            </div>
            <h3>
              {{ row.name }}
              <small v-if="row.year">{{ row.year }}</small>
            </h3>
          </div>
          <button class="yh-btn" :disabled="row.busy || pending.has(row.id)" @click="search(row)">
            {{ row.busy || pending.has(row.id) ? "搜索中…" : row.id ? "立即补搜" : "测试搜索" }}
          </button>
        </div>
        <p v-if="!row.id && !row.at" class="yh-muted">用 Blender 基金会的开放影片检查连接，不创建订阅或离线任务。</p>
        <div v-if="row.missing?.length" class="yh-muted">
          待补第 {{ row.missing.slice(0, 15).join("、") }}{{ row.missing.length > 15 ? "…" : "" }} 集
        </div>
        <div v-if="row.at" class="yh-meta">
          <span>{{ date(row.at) }} · {{ row.items.length }} 个候选</span>
          <details v-if="Object.keys(row.filtered || {}).length">
            <summary>查看过滤原因</summary>
            <span v-for="(count, reason) in row.filtered" :key="reason">{{ reason }} {{ count }} 条　</span>
          </details>
        </div>
        <p v-if="row.message && !row.busy" :class="row.failed ? 'yh-notice' : 'yh-muted'">{{ row.message }}</p>
        <div v-for="item in row.items.slice(0, expanded.has(row.id) ? 20 : 3)" :key="item.resource_ref" class="yh-item">
          <div class="yh-title">{{ item.title }}</div>
          <div class="yh-tags">
            <b v-if="item.subtitle" :title="item.subtitle">中文字幕</b>
            <b v-if="item.resolution">{{ item.resolution }}</b>
            <span v-if="item.size">{{ size(item.size) }}</span>
            <span v-if="item.update_time">发布于 {{ item.update_time }}</span>
            <span v-for="why in item.reasons" :key="why">{{ why }}</span>
            <span v-for="why in item.review" :key="why" class="yh-warn">{{ why }}</span>
          </div>
          <div class="yh-actions">
            <a :href="item.source_url" target="_blank" rel="noopener noreferrer" class="yh-link">原站详情 ↗</a>
            <button
              v-if="row.id"
              class="yh-btn yh-primary"
              :disabled="!!item.order || row.busy || sending"
              @click="ask(row, item)">
              {{ item.order || "提交到 115" }}
            </button>
          </div>
        </div>
        <button v-if="row.items.length > 3" class="yh-more" @click="more(row.id)">
          {{ expanded.has(row.id) ? "收起" : "查看其余 " + (row.items.length - 3) + " 个版本" }}
        </button>
      </article>
    </template>
    <dialog ref="confirmDialog" class="yh-dialog" @cancel="cancelConfirm">
      <template v-if="selection">
        <h3>确认提交到 115？</h3>
        <p class="yh-title">{{ selection.item.title }}</p>
        <p v-if="selection.item.review.length" class="yh-warn">{{ selection.item.review.join(" · ") }}</p>
        <p>将按 115 助手现有目录和整理规则添加一个离线任务。整包可能包含已有剧集，请确认你有权获取该资源。</p>
        <p v-if="sendError" role="alert" class="yh-notice">{{ sendError }}</p>
        <div class="yh-actions">
          <button :disabled="sending" class="yh-btn" @click="confirmDialog.close()">取消</button>
          <button :disabled="sending || !!sendError" class="yh-btn yh-primary" @click="submit">
            {{ sending ? "提交中…" : "确认提交" }}
          </button>
        </div>
      </template>
    </dialog>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue"
import { createApiClient } from "../api/client.js"

const props = defineProps({
  api: { required: true },
  pluginId: { type: String, default: "CloudSubscribe" },
  navKey: String,
})
const emit = defineEmits(["close"])
const api = createApiClient(props.api, () => props.pluginId)
const rows = ref([]),
  ready = ref(false),
  auto = ref(false),
  saving = ref(false)
const expanded = ref(new Set()),
  pending = ref(new Set()),
  error = ref(""),
  notice = ref("")
const selection = ref(null),
  confirmDialog = ref(null),
  sending = ref(false),
  sendError = ref("")
const active = computed(() => rows.value.filter((r) => r.id))
let timer,
  seq = 0,
  alive = true
const date = (t) =>
  new Date(t * 1000).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })
const size = (n) => (n >= 1073741824 ? (n / 1073741824).toFixed(2) + " GB" : (n / 1048576).toFixed(1) + " MB")
const message = (e) =>
  typeof e?.response?.data?.detail === "string" ? e.response.data.detail : "请求未完成，请刷新后核对状态。"

async function load() {
  const current = ++seq
  clearTimeout(timer)
  try {
    const data = await api.get("yhg/board")
    if (!data.success) throw Error()
    if (current !== seq) return
    rows.value = data.rows
    auto.value = data.auto
    error.value = ""
    ready.value = true
  } catch (e) {
    if (current === seq) error.value = message(e)
  } finally {
    if (alive && current === seq) timer = setTimeout(load, rows.value.some((r) => r.busy) ? 2000 : 45000)
  }
}
async function search(row) {
  pending.value.add(row.id)
  notice.value = ""
  try {
    await api.post("yhg/search", { sid: row.id })
    await load()
  } catch (e) {
    error.value = message(e)
  } finally {
    pending.value.delete(row.id)
  }
}
async function toggle() {
  saving.value = true
  try {
    await api.post("yhg/options", { auto: !auto.value })
    await load()
  } catch (e) {
    error.value = message(e)
  } finally {
    saving.value = false
  }
}
function more(id) {
  expanded.value.has(id) ? expanded.value.delete(id) : expanded.value.add(id)
}
function ask(row, item) {
  sendError.value = ""
  selection.value = { sid: row.id, item }
  confirmDialog.value.showModal()
}
function cancelConfirm(e) {
  if (sending.value) e.preventDefault()
}
async function submit() {
  if (sending.value || !selection.value) return
  sending.value = true
  try {
    const result = await api.post("yhg/submit", {
      sid: selection.value.sid,
      ref: selection.value.item.resource_ref,
      confirmed: true,
    })
    if (!result.success) throw Error()
    notice.value = "115 已接收任务，请在 115 助手中查看进度。"
    confirmDialog.value.close()
  } catch (e) {
    sendError.value = message(e)
  } finally {
    sending.value = false
    await load()
  }
}
onMounted(load)
onUnmounted(() => {
  alive = false
  clearTimeout(timer)
})
</script>

<style scoped>
.yh-board {
  --ink: rgb(var(--v-theme-on-surface, 32, 45, 51));
  --neutral: rgba(var(--v-theme-on-surface, 32, 45, 51), 0.68);
  --line: rgba(var(--v-theme-on-surface, 32, 45, 51), 0.13);
  --mint: rgb(var(--v-theme-primary, 16, 126, 111));
  --paper: rgb(var(--v-theme-surface, 255, 255, 255));
  max-width: 940px;
  margin: auto;
  padding: clamp(12px, 3vw, 28px);
  font: inherit;
  color: var(--ink);
  line-height: 1.5;
}
.yh-top,
.yh-row,
.yh-subhead,
.yh-tags,
.yh-actions,
.yh-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.yh-top,
.yh-subhead,
.yh-actions {
  justify-content: space-between;
}
.yh-flower {
  display: grid;
  place-content: center;
  width: 48px;
  height: 48px;
  border-radius: 15px;
  background: #e1f6ef;
  color: #087966;
}
.yh-board h2,
.yh-board h3,
.yh-board p {
  margin: 0;
  letter-spacing: normal;
}
.yh-board h2 {
  font-size: 22px;
}
.yh-board h3 {
  font-size: 17px;
}
.yh-board h3 small {
  color: var(--neutral);
  font-weight: 400;
  margin-left: 6px;
}
.yh-board p {
  margin: 10px 0;
}
.yh-board .yh-intro {
  margin: 14px 0 24px;
}
.yh-card,
.yh-empty {
  margin-top: 14px;
  padding: clamp(14px, 2vw, 22px);
  border-radius: 16px;
  border: 1px solid var(--line);
  background: var(--paper);
}
.yh-empty {
  padding: 30px 14px;
  text-align: center;
}
.yh-example {
  border-style: dashed;
}
.yh-muted,
.yh-meta,
.yh-tags {
  color: var(--neutral);
  font-size: 13px;
}
.yh-kicker {
  color: var(--mint);
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 3px;
}
.yh-link,
.yh-btn,
.yh-tag,
.yh-more {
  cursor: pointer;
  font: inherit;
  font-size: 14px;
  font-weight: 600;
  color: var(--mint);
  text-decoration: none;
}
.yh-btn,
.yh-tag {
  border: 1px solid var(--line);
  padding: 8px 14px;
  border-radius: 10px;
  min-height: 40px;
}
.yh-btn:hover,
.yh-more:hover,
.yh-tag:hover {
  background: rgba(120, 145, 145, 0.09);
}
.yh-switch {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--neutral);
  font-size: 13px;
}
.yh-switch i {
  width: 28px;
  height: 16px;
  border-radius: 10px;
  background: #8d9699;
  padding: 3px;
}
.yh-switch i:after {
  content: "";
  display: block;
  background: white;
  border-radius: 50%;
  width: 10px;
  height: 10px;
}
.yh-switch[aria-checked="true"] i {
  background: #078368;
}
.yh-switch[aria-checked="true"] i:after {
  transform: translateX(12px);
}
.yh-board button:disabled {
  opacity: 0.55;
  cursor: default;
}
.yh-board .yh-primary {
  background: #087660;
  color: #fff;
  border-color: transparent;
}
.yh-board .yh-primary:hover {
  background: #056450;
}
.yh-meta {
  gap: 8px;
  margin-top: 12px;
}
.yh-meta summary {
  cursor: pointer;
}
.yh-name {
  flex: 1;
  min-width: 155px;
  overflow-wrap: anywhere;
}
.yh-item {
  border-top: 1px solid var(--line);
  padding-top: 15px;
  margin-top: 15px;
}
.yh-title {
  font-size: 15px;
  font-weight: 600;
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.yh-tags {
  gap: 6px 12px;
  margin: 8px 0 12px;
}
.yh-tags b {
  color: var(--mint);
}
.yh-more {
  display: block;
  border-top: 1px solid var(--line);
  margin-top: 16px;
  width: 100%;
  padding: 12px 0 0;
}
.yh-warn {
  color: #b16d09;
}
.yh-board .yh-notice,
.yh-success {
  padding: 12px;
  border-radius: 10px;
  background: #fff1db;
  color: #814509;
  font-size: 14px;
}
.yh-success {
  background: #dcf8ee;
  color: #04604c;
  margin: 12px 0;
}
.yh-dialog {
  background: var(--paper);
  color: var(--ink);
  margin: auto;
  border: none;
  border-radius: 18px;
  padding: 24px;
  max-width: min(440px, 92vw);
  font-size: 14px;
}
.yh-dialog::backdrop {
  background: #11212380;
}
.yh-dialog .yh-actions {
  margin-top: 20px;
}
@media (max-width: 520px) {
  .yh-board {
    padding: 10px;
  }
  .yh-flower {
    display: none;
  }
  .yh-btn,
  .yh-tag {
    font-size: 13px;
    padding: 8px 10px;
  }
  .yh-board h3 {
    font-size: 16px;
  }
  .yh-top {
    gap: 8px;
  }
}
</style>
