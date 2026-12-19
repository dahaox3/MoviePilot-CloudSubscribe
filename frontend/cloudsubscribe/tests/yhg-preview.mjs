// 在构建产物上验证 MP 的三个联邦入口、前端路由和提交确认流程。
import assert from "node:assert/strict"
import * as vue from "vue"
import { get, init } from "../dist/assets/remoteEntry.js"
import { existsSync } from "node:fs"

const css = []
globalThis.document = {
  createElement: () => ({}),
  head: { appendChild: (link) => css.push(link.href) },
}
init({ vue: { [vue.version]: { get: async () => () => vue } } })
const entry = async (name) => (await get("./" + name))()
const page = await entry("AppPage")
for (const component of [page, await entry("Config"), await entry("Page")]) {
  assert.equal(typeof component.setup, "function")
}
assert.ok(css.length && css.every((url) => existsSync(new URL(url))))

function element(tag, text = "") {
  return {
    tag,
    text,
    children: [],
    props: {},
    parent: null,
    showModal() {
      this.open = true
    },
    close() {
      this.open = false
    },
  }
}
function remove(node) {
  if (node.parent) node.parent.children.splice(node.parent.children.indexOf(node), 1)
  node.parent = null
}
const renderer = vue.createRenderer({
  createElement: (tag) => element(tag),
  createText: (text) => element("#text", text),
  createComment: () => element("#comment"),
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1],
  patchProp: (node, key, prev, val) => {
    node.props[key] = val
  },
  setScopeId() {},
  setElementText: (node, text) => {
    node.text = text
    node.children = []
  },
  setText: (node, text) => {
    node.text = text
  },
  remove,
  insert(node, parent, anchor) {
    remove(node)
    node.parent = parent
    const pos = anchor ? parent.children.indexOf(anchor) : parent.children.length
    parent.children.splice(pos, 0, node)
  },
})
const root = element("main")
const tree = (node) => [node, ...node.children.flatMap(tree)]
const find = (fn) => tree(root).find(fn)
const button = (label) =>
  find(
    (n) =>
      n.tag === "button" &&
      tree(n)
        .map((i) => i.text)
        .join("")
        .trim() === label,
  )
const ref = "a".repeat(40)
const candidate = { resource_ref: ref, title: "Example 2008 中字", subtitle: "中字", reasons: ["片名匹配"], review: [] }
const demo = { id: 0, name: "Big Buck Bunny", items: [] }
const rows = [demo]
let auto = true
const sent = []
const base = "plugin/CloudSubscribe/yhg/"
const api = {
  get: async (path) => {
    assert.equal(path, base + "board")
    return { data: { success: true, auto, rows: structuredClone(rows) } }
  },
  post: async (path, data) => {
    if (path === base + "search") {
      assert.deepEqual(data, { sid: 0 })
      demo.items = [candidate]
    } else if (path === base + "options") auto = data.auto
    else if (path === base + "submit") sent.push(data)
    else assert.fail(path)
    return { success: true }
  },
}
const app = renderer.createApp(page, { api, pluginId: "CloudSubscribe", navKey: "main" })
const flush = () => new Promise((resolve) => setImmediate(resolve))
const click = async (label) => {
  const b = button(label)
  assert.ok(b, label)
  assert.ok(!b.props.disabled, label)
  await b.props.onClick({})
  await flush()
}
app.mount(root)
try {
  await flush()
  await click("测试搜索")
  assert.ok(!button("提交到 115"))
  assert.ok(find((n) => n.text === candidate.title))
  assert.ok(find((n) => n.text === "中文字幕"))
  await click("自动搜索已开")
  assert.equal(auto, false)
  rows.unshift({ id: 12, name: "Example", items: [candidate] })
  await click("刷新列表")
  await click("提交到 115")
  assert.equal(find((n) => n.tag === "dialog").open, true)
  await click("取消")
  assert.equal(sent.length, 0)
  await click("提交到 115")
  await click("确认提交")
  assert.deepEqual(sent, [{ sid: 12, ref, confirmed: true }])
  assert.equal(find((n) => n.tag === "dialog").open, false)
  console.log("MP Vue entries, search, toggle and confirmation OK")
} finally {
  app.unmount()
}
