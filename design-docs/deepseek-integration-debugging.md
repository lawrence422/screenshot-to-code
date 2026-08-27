# DeepSeek 接入 screenshot-to-code 的完整排错记录

> 适用范围：将 **DeepSeek（OpenAI 兼容 /chat/completions 或 /responses）** 接入本项目的 Docker 部署流程。
> 目的：记录本次把 `deepseek-v4-flash-vision-exp` 跑通所面对的全部障碍、逐层根因与最终解法，方便未来复用、避免重复踩坑。

> ✅ **最终状态：全链路跑通，无报错**（前端打字机动画正常、生成代码成功）。
> 达成条件：后端消息降频 + 前端 rAF 缓冲打字机 + 容器清空 Docker 自动注入的死代理 + video 抽帧。

---

## 一、背景与目标

- 项目：`screenshot-to-code`（React/Vite 前端 + FastAPI 后端），Docker Compose 部署（backend + frontend 两个容器）。
- 需求：只用 DeepSeek（`deepseek-v4-flash-vision-exp`），`.env` 只配 `DEEPSEEK_API_KEY`，让它作为唯一代码生成模型工作。
- 最终目标功能：
  1. video 模式下用 DeepSeek 生成代码；
  2. 前端 LLM 输出带**打字机动画**（逐字显示，不停顿、不崩）；
  3. 全程无超时 / 无 WebSocket 断连。

---

## 二、总体路线图（按踩坑先后）

```
选模型与路由
  → 密钥读取
  → 模型选择(video 强制 Gemini 的问题)
  → 视频作为图像输入不被 DeepSeek 接受(抽帧)
  → 抽帧依赖 moviepy + ffmpeg
  → 容器网络:代理/直连问题
  → 前端消息风暴(渲染/代理 keepalive)
  → 打字机动画(前端节流)
```

下面按阶段详细展开。

---

## 三、逐个问题的诊断与修复

### 阶段 0：模型/密钥/路由打通

**现象**：选择 DeepSeek 模型时反复报
`No OpenAI, DeepSeek, Anthropic, or Gemini API key found`。

**诊断过程**：
- `.env` 里确实有 `DEEPSEEK_API_KEY`（`docker compose exec backend printenv | grep  DEEPSEEK` 能看到）。
- 容器里 `generate_code.py` 是**新代码**（有 `deepseekApiKey`）。
- 日志 `Using deepseekApiKey from environment variable` 说明密钥已读入。

**真正的根因**：
用户上传的是**视频**，进入的是 **video 模式**。`backend/routes/generate_code.py` 的 `_get_variant_models` 里写死：
```python
if input_mode == "video":
    if not gemini_api_key:
        raise Exception("Video mode requires a Gemini API key ...")
```
用户只有 DeepSeek、没有 Gemini，于是抛错被统一 catch 成了"没有 key"。

**修复**：让 video 模式回退到 OpenAI 系的视觉模型：
```python
if input_mode == "video":
    if gemini_api_key:
        return list(VIDEO_VARIANT_MODELS)
    if openai_api_key or deepseek_api_key:
        return list(OPENAI_ONLY_MODELS)   # = deepseek-v4-flash-vision-exp
    raise Exception("Video mode requires a Gemini or DeepSeek API key ...")
```

**调试经验**：报错文本是被主干 `except` 吞掉后二次包装的，**别直接信表面文案**——要看原始堆栈 / `docker compose logs backend` 里更早的 `raise`，常能定位到"视频分支硬要求 Gemini"这种逻辑根因。

---

### 阶段 1：DeepSeek 拒绝视频作为图像输入

**现象**：video 模式改为 DeepSeek 后，
```
Error code: 400 - {'error': {'message': 'input[1]: You have uploaded an unsupported image. Please make sure your image is valid and has one of the following formats: webp, png, jpeg, and gif.'}}
```

**诊断过程**：
- 这个 app 对 OpenAI 系模型走 **Responses API**：`openai.py` 的 `_convert_message_to_responses_input` 把所有 `image_url` 一律转成 `input_image`。
- 前端把视频 dataURL（`data:video/mp4;base64,...`）也塞进 `image_url` 槽位 → DeepSeek 当成图片拒绝。

**根因**：DeepSeek 只接受静态图片（webp/png/jpeg/gif），不接受原始视频。

**修复方向（按用户要求"报错才重试"）**：
在 `openai.py` 的 `stream_turn` 捕获 `BadRequestError`，命中的关键词为 `unsupported image / not support / image format / invalid_request_error` 时，对 `data:video/*` 的 input 抽帧成 JPEG 后**重试一次**。
新增 `backend/video/utils.py` 的 `video_data_url_to_frame_data_urls()` 负责转换。

**调试经验**：通过在前端 DevTools → Network → WS 帧 + 后端日志双层确认：400 是 DeepSeek `responses.create` 在请求阶段就抛的。抽帧重试要加在**错误捕获处**而非调用前，避免无谓解码。

---

### 阶段 2：抽帧失败——moviepy 需要文件路径 + ffmpeg

**现象**：加了抽帧重试后，`converted_any` 一直 False，仍报 400。

**诊断过程**：
1. 在 `_extract_video_frames_for_error` 加 `[VIDEO-DEBUG]`/`[STREAM-DEBUG]` 打印（`flush=True`），逐层确认走到了哪。
2. 日志显示：
   - `content[0] type=input_image url_prefix='data:video/mp4;base64,...'`（匹配成功）
   - `frames=0`（**抽帧返回空**）
   - `[VIDEO] failed to extract frames: '_io.BytesIO' object has no attribute 'endswith'`

**两个根因叠加**：
- `moviepy 1.0.3` 的 `VideoFileClip` **必须传文件路径**，不能传 `BytesIO`（内部会 `.endswith()` 判扩展名）。
- 容器镜像 `python:3.12.3-slim-bookworm` **没有 ffmpeg**，moviepy 解码 mp4 依赖它。

**修复**：
1. `generate_video_frames` 改：先 `tempfile.NamedTemporaryFile(suffix=".mp4")` 写入视频字节，再 `VideoFileClip(tmp_path)`。
2. 后端 Dockerfile 增加：
   ```dockerfile
   RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
   ```

**调试经验**：
- **错误栈最末一行（cause）往往才是根因**，如 `'_io.BytesIO' object has no attribute 'endswith'` 直指"传了流而不是路径"。
- `_extract_video_frames_for_error` 遍历的是 `{"role", "content"}` 结构，视频在 `content[]` 里的 `input_image` 子项，不是顶层 `type=image_url`。**先打印结构再写遍历逻辑**。
- 关键中间产物：
  ```
  [MSGCOUNTS] {'thinking': 408, 'assistant': 622, 'toolStart': 8, 'setCode': 771, 'toolResult': 8}
  ```
  这个计数器是诊断消息风暴的核心工具。

---

### 阶段 3：DeepSeek `.env` 代理相关的乌龙（API key 误用）

**现象**：后端直连 DeepSeek 时一度 `ConnectTimeout` / `httpcore.ConnectTimeout`，而 Windows/WSL 宿主直连 DeepSeek 只要 0.3s。

**诊断过程**：
- 宿主：`python3` 直连 `api.deepseek.com` → `401, 0.16s`（快，正常）。
- 容器内（无论 bridge 还是 `network_mode: host`）直连 → 超时。
- 用 `docker compose exec backend printenv | grep -i proxy` 发现容器里有：
  ```
  HTTP_PROXY=http://172.21.192.1:7890
  HTTPS_PROXY=http://172.21.192.1:7890
  ```

**根因（关键乌龙）**：
**Docker Engine 会读取宿主机配置的代理环境变量并自动注入到所有容器**（build 和 runtime）。用户当时 Clash 代理（`7890`）是**关闭**的，所以容器里所有 HTTPS 出站都被转发到一个**死掉的代理地址** → 超时。这不是 DNS、不是网络栈，而是"容器被强制走了失效代理"。

**修复**：在 `docker-compose.yml` 给 backend（必要时 frontend）显式清空注入的代理：
```yaml
backend:
  environment:
    HTTP_PROXY: ""
    HTTPS_PROXY: ""
    ALL_PROXY: ""
```

**调试经验**：**"同一个 IP，宿主能连、容器不能"**时，第一件事是 `docker compose exec <svc> printenv | grep -i proxy`——Docker 自动注入代理是最隐蔽的"假网络问题"。`network_mode: host` 验证（容器能访问宿主 7001）证明不是网络栈差异，从而锁定到环境变量。

---

### 阶段 4：前端消息风暴 → React 渲染崩溃 / WS 1006

**现象**：DeepSeek 通了，但前端反复：
- `Connection closed 1006`（异常断开）
- `Warning: Maximum update depth exceeded`（React 渲染循环/积压）
- 前端 DevTools WS 帧里出现海量 `thinking` 消息（`"0"`, `"."`, `"0.08"` 逐字符增量）

**诊断过程**：
- 后端 `[MSGCOUNTS]` 证实一次请求发了 **1800+ 条** WS 消息：
  ```
  {'thinking': 323~426, 'assistant': ~600, 'setCode': 724~920}
  ```
- 前端 `generateCode.ts:75` 的 `ws.onmessage` 对**每条消息**都 `setState`（`appendCommitCode`/`appendAgentEventContent`），每条都重建整个 commit 状态树。

**根因**：**后端转发太碎 + 前端逐条 setState**。DeepSeek 高推理输出以逐字符增量流式返回，两端叠加造成 React 渲染爆炸 → 浏览器 WebSocket 连接被中断（1006）。

**修复（后端降频 + 前端节流两层都做）**：
1. 后端 `engine.py`：把 `thinking_delta`/`assistant_delta` **累积到 ~500 字符**才发一条 WS；`_handle_streamed_tool_delta` 的 `setCode` 阈值从 40 → **800 字符**；`_stream_code_preview` 的 `max_chunks` 从 18 → 4。
2. 前端 `App.tsx`：把 `onChange`/`onThinking`/`onAssistant` 的增量写入**缓冲**，用 `requestAnimationFrame` 以固定低频把缓冲合并后写到 store（见阶段 5 的打字机实现）。

**调试经验**：
- 用后端 `[MSGCOUNTS]` 计数器量化每条消息类型数量，**用数字而非感觉**判断谁在风暴。
- `keepalive ping timeout`(1011) 出现时，是 **WS 代理层**因为帧积压判定后端假死——此时无关 React，纯粹是"消息太密 / 后端响应太慢"。

---

### 阶段 5：前端打字机动画

**需求**：LLM 输出要像打字机一样**逐字**显示，不要一段一段跳，且不崩。

**方案**：前端缓冲 + 每帧只向 store 喂少量字符，形成逐字动画。
- `codeBuffers` / `eventBuffers` 累积 WS 增量。
- `requestAnimationFrame` 每帧调 `typewriteFrom(kind, key, variantIndex, eventId?, count=12)`：从缓冲队首取 12 字符 `appendCommitCode`/`appendAgentEventContent`，剩余留到下帧。
- 完成/取消/错误时 `flushNow()` 一次性喂完剩余缓冲（用 `Number.MAX_SAFE_INTEGER` 作 count）。

**编写时的关键坑（都在 typewriteFrom / flush）**：
- `eventId` 形如 `thinking-<variantIndex>-<rand>`，variant 下标是 `split("-")[1]`（**第二个**段），不是第一个——写错会 `Number("thinking")=NaN`，导致内容写入失败（"一个字都不打")。
- `Record` 实例**没有** `.keys()`，必须用 `Object.keys(map)`，否则 TS 报 `Property 'keys' does not exist` 。
- 用 `requestAnimationFrame` 自驱动循环（`rafId = requestAnimationFrame(step)`），并设 `active` 标志，在网络结束/取消时停掉。
- 想"打字机动画"就不该在后端把消息压成超大块整发——`setCode` 若整条甩给前端会一段一段出。前端打字机是按字符喂，兼容后端发小增量。

---

## 四、最终代码关键片段速览

### backend/video/utils.py（新增）
```python
def generate_video_frames(video_bytes, interval_seconds=3.0):
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
        tmp.write(video_bytes); tmp_path = tmp.name
    try:
        clip = VideoFileClip(tmp_path)      # moviepy: 必须文件路径
        ...
        while t < duration:                 # 每隔 interval_seconds 抽一帧
            rgb = Image.fromarray(clip.get_frame(t)).convert("RGB")
            save JPEG; t += interval
    finally:
        clip.close(); os.unlink(tmp_path)

def video_data_url_to_frame_data_urls(video_data_url, interval_seconds=3.0): ...  # data:video/* → [data:image/jpeg;...]
```

### backend/agent/providers/openai.py（核心改动）
```python
try:
    state = await self._run_once(params, on_event)
except BadRequestError as e:
    if self._extract_video_frames_for_error(e):   # 命中 "unsupported image" 时抽帧转 JPEG
        params["input"] = self._input_items
        state = await self._run_once(params, on_event)   # 重试一次
    else:
        raise
```

### backend/agent/engine.py（消息降频 + 计数）
- thinking/assistant：`_buffered_send(..., flush_chars=500)`。
- setCode 阈值 40 → 800；`_stream_code_preview` `max_chunks` 18 → 4。
- `_send` 里 `_msg_counts[type] += 1`，`run()` 结束时 `print([MSGCOUNTS] ...)`。

### frontend/src/App.tsx（打字机）
```ts
const codeBuffers: Record<number, string> = {};
const eventBuffers: Record<string, string> = {};
const TYPEWRITER_CHARS_PER_FRAME = 12;
const step = () => {
  if (!active) return;
  Object.keys(codeBuffers).forEach(k => typewriteFrom("code", k, Number(k)));
  Object.keys(eventBuffers).forEach(k => typewriteFrom("event", k, Number(k.split("-")[1]), k));
  rafId = requestAnimationFrame(step);
};
```
`onChange/onThinking/onAssistant` 只写缓冲；终端回调（complete/cancel/error）里 `active=false; cancelAnimationFrame; flushNow()`。

### docker-compose.yml（网络）
- backend `network_mode: host`（也可不用，关键是下一步清代理）。
- backend & frontend `environment: HTTP_PROXY/HTTPS_PROXY/ALL_PROXY: ""` 清掉 Docker 自动注入的死代理。
- frontend `PROXY_CODEGEN_BACKEND=http://host.docker.internal:7001` + `extra_hosts: host.docker.internal:host-gateway`，避免写死网桥 IP。

---

## 五、快速排查清单（未来 debug 直接照此）

当 DeepSeek/容器链路出问题时，按顺序执行：

1. **看后端完整日志**：`docker compose logs backend --tail=200`
   - 找 `Received params` / `Generating xxx code in xxx mode` 确认请求是否到达。
   - 找**原始堆栈的 cause 行**（最内层 `File ".../lib/..."` 除外时必有真因）。
2. **确认密钥**：`docker compose exec backend printenv | grep -i -E "deepseek|http_proxy|https_proxy"`
   - 有无 `DEEPSEEK_API_KEY`；
   - **有无 Docker 自动注入的 `HTTP_PROXY`/`HTTPS_PROXY`**（这是头号隐藏坑）。
3. **确认 DeepSeek 连通**（容器内 python，直连）：
   ```bash
   docker compose exec backend python3 -c "import urllib.request; print(urllib.request.urlopen(urllib.request.Request('https://api.deepseek.com/',headers={'Authorization':'Bearer x'}),timeout=10).status)"
   ```
   - `401`=通；`timeout`=`HTTP_PROXY` 走死代理 / 网络到 DeepSeek 不通。
4. **连接方式**：
   - 容器连容器：用 `http://host.docker.internal:7001`（前端→backend）。
   - 宿主能连、容器不能：查代理 env；必要时给容器清空代理再测。
5. **消息风暴类（4xx/1006/keepalive 1011）**：
   - 看 `[MSGCOUNTS]`：哪类消息最多（thinking/assistant/setCode）。
   - 太多→放大后端合并阈值；前端必须缓冲 + rAF 节流，禁止逐条 setState。
6. **视频/图片输入 400 "unsupported image"**：
   - 确保容器有 `ffmpeg`（`which ffmpeg`）。
   - 抽帧函数用**临时文件路径**喂 moviepy，不要传 `BytesIO`。
   - 遍历的是 `content[]` 里的 `input_image`，eventId/数组 index 别取错段。

---

## 六、关键教训（Lessons Learned）

1. **别信二次包装的错误文案**：app 常把内部异常 catch 后吐通用消息（"No API key"）。一定要导原始堆栈/日志定位。
2. **"宿主能连容器不能"几乎总是代理 env**：先 `printenv | grep -i proxy`，再谈 DNS/网络。
3. **Docker 会自动注入宿主的 `HTTP_PROXY`**：Clash 一关，容器所有 HTTPS 就全超时——这是最隐蔽的坑。
4. **moviepy `VideoFileClip` 不吃字节流**：必须临时文件路径；且容器必须装 `ffmpeg`。
5. **流式消息风暴有两个层面**：后端转发碎 + 前端逐条 setState。两层都要治；量化用 `[MSGCOUNTS]`。
6. **`keepalive ping timeout`(1011) = 代理层帧积压**，不是浏览器 bug——表示后端响应太慢/消息太密。
7. **前端打字机 = 缓冲 + rAF 按字符喂**；`Object.keys()`、`split("-")[1]` 这类小细节写错会导致"一个字都不显示"。
