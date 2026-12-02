"""多模态媒体生成路由（图片/视频代理生成）"""
import asyncio
import json as _json
import logging
import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from app.core.llm_helper import refresh_credentials, load_model_config, is_image_model, _is_video_model_name

logger = logging.getLogger("media_subroute")
router = APIRouter()


def _find_stored_key_by_id(key_id: str) -> str:
    """按 keyId 查找存储的明文密钥（仅供后端内部使用）"""
    config = load_model_config()
    for m in config.get("models", []):
        for e in (m.get("apiKeys") or []):
            if isinstance(e, dict) and e.get("keyId") == key_id:
                k = e.get("key", "")
                if k:
                    return k
    return ""


@router.post("/generate-image")
async def generate_image_proxy(request: dict):
    """代理生图请求：接收 prompt + model 配置，调用 /images/generations，返回 base64 图片"""
    refresh_credentials()
    prompt = request.get("prompt", "")
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt 不能为空")

    provider = request.get("provider", "")
    model_id = request.get("modelId", "")
    api_key = request.get("apiKey", "")
    base_url = request.get("baseUrl", "")
    # 防御：modelId 为空或指向不存在模型时，回退到配置中第一个 image 能力模型，避免发送到不存在的模型
    if not model_id:
        try:
            _cfg = load_model_config()
            _img = next((m for m in _cfg.get("models", []) if is_image_model(m)), None)
            if _img:
                model_id = _img.get("modelId") or _img.get("id")
                provider = _img.get("provider", provider)
                base_url = base_url or _img.get("baseUrl", "")
        except Exception as e:
            logger.debug("生图模型自动回退探测失败: %s", e)
    if not api_key and request.get("keyId"):
        api_key = _find_stored_key_by_id(request.get("keyId", ""))
    if not api_key:
        raise HTTPException(status_code=400, detail="API Key 不能为空")

    base = (base_url or "").rstrip("/")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    # 图片参数
    width = request.get("width", 1024)
    height = request.get("height", 1024)
    steps = request.get("steps", 20)
    guidance_scale = request.get("guidanceScale", 7.5)
    seed = request.get("seed")
    negative_prompt = request.get("negativePrompt", "")

    payload = {
        "model": model_id,
        "prompt": prompt,
        "size": f"{width}x{height}",
        "n": 1,
    }
    is_agnes = ("agnes" in (provider or "")) or ("agnes-image" in (model_id or ""))
    extra_body = {}
    if not is_agnes:
        if steps:
            extra_body["steps"] = steps
        if guidance_scale:
            extra_body["cfg_scale"] = guidance_scale
        if seed is not None:
            extra_body["seed"] = seed
        if negative_prompt:
            extra_body["negative_prompt"] = negative_prompt
    if extra_body:
        payload["extra_body"] = extra_body
    if is_agnes:
        payload.setdefault("extra_body", {})["response_format"] = "b64_json"

    try:
        async with httpx.AsyncClient(timeout=300.0, trust_env=False) as client:
            resp = await client.post(f"{base}/images/generations", json=payload, headers=headers)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="生图请求超时")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接生图接口: {e}")

    if resp.status_code != 200:
        detail = resp.text[:300] if resp.text else f"HTTP {resp.status_code}"
        raise HTTPException(status_code=502, detail=f"生图失败: {detail}")

    data = resp.json()
    items = data.get("data") or []
    if not items:
        raise HTTPException(status_code=502, detail="生图接口未返回图片")

    first = items[0]
    if first.get("b64_json"):
        return {"code": 0, "data": {"imageBase64": first["b64_json"], "format": "png"}}
    if first.get("url"):
        return {"code": 0, "data": {"imageUrl": first["url"]}}
    raise HTTPException(status_code=502, detail="不支持的图片返回格式")


@router.post("/generate-image/stream")
async def generate_image_stream(request: dict):
    """SSE 流式生图端点：返回 image_start → image_progress* → image_result → image_end"""
    refresh_credentials()
    prompt = request.get("prompt", "")
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt 不能为空")

    provider = request.get("provider", "")
    model_id = request.get("modelId", "")
    api_key = request.get("apiKey", "")
    base_url = request.get("baseUrl", "")

    if not model_id:
        try:
            _cfg = load_model_config()
            _img = next((m for m in _cfg.get("models", []) if is_image_model(m)), None)
            if _img:
                model_id = _img.get("modelId") or _img.get("id")
                provider = _img.get("provider", provider)
                base_url = base_url or _img.get("baseUrl", "")
        except Exception as e:
            logger.debug("流式生图模型自动回退探测失败: %s", e)
    if not api_key and request.get("keyId"):
        api_key = _find_stored_key_by_id(request.get("keyId", ""))
    if not api_key:
        raise HTTPException(status_code=400, detail="API Key 不能为空")

    base = (base_url or "").rstrip("/")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    width = request.get("width", 1024)
    height = request.get("height", 1024)
    steps = request.get("steps", 20)
    guidance_scale = request.get("guidanceScale", 7.5)
    seed = request.get("seed")
    negative_prompt = request.get("negativePrompt", "")

    payload = {
        "model": model_id,
        "prompt": prompt,
        "size": f"{width}x{height}",
        "n": 1,
    }
    is_agnes = ("agnes" in (provider or "")) or ("agnes-image" in (model_id or ""))
    extra_body = {}
    if not is_agnes:
        if steps:
            extra_body["steps"] = steps
        if guidance_scale:
            extra_body["cfg_scale"] = guidance_scale
        if seed is not None:
            extra_body["seed"] = seed
        if negative_prompt:
            extra_body["negative_prompt"] = negative_prompt
    if extra_body:
        payload["extra_body"] = extra_body
    if is_agnes:
        payload.setdefault("extra_body", {})["response_format"] = "b64_json"

    async def event_stream():
        queue: asyncio.Queue = asyncio.Queue()
        image_task = None
        heartbeat_task = None

        async def emit_sse(event_type: str, data: dict):
            await queue.put(f"data: {_json.dumps({'type': event_type, **data}, ensure_ascii=False)}\n\n")

        async def do_image_request():
            try:
                async with httpx.AsyncClient(timeout=300.0, trust_env=False) as client:
                    resp = await client.post(f"{base}/images/generations", json=payload, headers=headers)
                await queue.put(("result", resp))
            except Exception as e:
                await queue.put(("error", e))

        async def send_heartbeats():
            try:
                while True:
                    await asyncio.sleep(5)
                    await emit_sse("image_progress", {"status": "processing", "message": "正在生成图片…"})
            except asyncio.CancelledError:
                logger.debug("生图心跳任务正常退出")

        try:
            await emit_sse("image_start", {"message": "开始生成图片…"})
            yield await queue.get()

            image_task = asyncio.create_task(do_image_request())
            heartbeat_task = asyncio.create_task(send_heartbeats())

            image_done = False
            while not image_done:
                item = await queue.get()
                if isinstance(item, tuple):
                    tag, payload_data = item
                    if tag == "error":
                        heartbeat_task.cancel()
                        try:
                            await heartbeat_task
                        except asyncio.CancelledError:
                            logger.debug("心跳任务已取消")
                        if isinstance(payload_data, httpx.TimeoutException):
                            await emit_sse("image_error", {"message": "生图请求超时，请重试"})
                        elif isinstance(payload_data, httpx.HTTPError):
                            await emit_sse("image_error", {"message": f"无法连接生图接口: {payload_data}"})
                        else:
                            await emit_sse("image_error", {"message": f"生图异常: {payload_data}"})
                        yield await queue.get()
                        image_done = True
                    elif tag == "result":
                        resp = payload_data
                        heartbeat_task.cancel()
                        try:
                            await heartbeat_task
                        except asyncio.CancelledError:
                            logger.debug("心跳任务已取消")

                        if resp.status_code != 200:
                            detail = resp.text[:300] if resp.text else f"HTTP {resp.status_code}"
                            await emit_sse("image_error", {"message": f"生图失败: {detail}"})
                            yield await queue.get()
                            image_done = True
                            continue

                        data = resp.json()
                        items = data.get("data") or []
                        if not items:
                            await emit_sse("image_error", {"message": "生图接口未返回图片"})
                            yield await queue.get()
                            image_done = True
                            continue

                        first = items[0]
                        result_data = {}
                        if first.get("b64_json"):
                            result_data = {"imageBase64": first["b64_json"], "format": "png"}
                        elif first.get("url"):
                            result_data = {"imageUrl": first["url"]}
                        else:
                            await emit_sse("image_error", {"message": "不支持的图片返回格式"})
                            yield await queue.get()
                            image_done = True
                            continue

                        await emit_sse("image_result", result_data)
                        yield await queue.get()
                        await emit_sse("image_end", {"message": "图片生成完成"})
                        yield await queue.get()
                        image_done = True
                else:
                    yield item
                    if image_task.done():
                        continue

        except asyncio.CancelledError:
            if heartbeat_task and not heartbeat_task.done():
                heartbeat_task.cancel()
            if image_task and not image_task.done():
                image_task.cancel()
            await emit_sse("cancelled", {"message": "生图已取消"})
            yield await queue.get()
        finally:
            if heartbeat_task and not heartbeat_task.done():
                heartbeat_task.cancel()
            if image_task and not image_task.done():
                image_task.cancel()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/generate-video")
async def generate_video_proxy(request: dict):
    """代理生视频请求：接收 prompt + model 配置，调用 /videos/generations"""
    refresh_credentials()
    prompt = request.get("prompt", "")
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt 不能为空")

    provider = request.get("provider", "")
    model_id = request.get("modelId", "")
    api_key = request.get("apiKey", "")
    base_url = request.get("baseUrl", "")
    if not model_id:
        try:
            _cfg = load_model_config()
            _vid = next((m for m in _cfg.get("models", []) if _is_video_model_name(m.get("modelId") or m.get("id") or "")), None)
            if _vid:
                model_id = _vid.get("modelId") or _vid.get("id")
                provider = _vid.get("provider", provider)
                base_url = base_url or _vid.get("baseUrl", "")
        except Exception as e:
            logger.debug("生视频模型回退探测失败: %s", e)
    if not api_key and request.get("keyId"):
        api_key = _find_stored_key_by_id(request.get("keyId", ""))
    if not api_key:
        raise HTTPException(status_code=400, detail="API Key 不能为空")

    base = (base_url or "").rstrip("/")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    fps = request.get("fps", 16)
    num_frames = request.get("frames", 81)
    width = request.get("width", 832)
    height = request.get("height", 480)

    payload = {
        "model": model_id,
        "prompt": prompt,
        "fps": fps,
        "num_frames": num_frames,
        "size": f"{width}x{height}",
    }

    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            resp = await client.post(f"{base}/videos/generations", json=payload, headers=headers)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="生视频请求超时（300s），视频生成通常较慢")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接视频生成接口: {e}")

    if resp.status_code != 200:
        detail = resp.text[:300] if resp.text else f"HTTP {resp.status_code}"
        raise HTTPException(status_code=502, detail=f"生视频失败: {detail}")

    data = resp.json()
    items = data.get("data") or []
    if not items:
        raise HTTPException(status_code=502, detail="视频接口未返回数据")

    first = items[0]
    if first.get("url"):
        return {"code": 0, "data": {"videoUrl": first["url"]}}
    if first.get("b64_json"):
        return {"code": 0, "data": {"videoBase64": first["b64_json"], "format": "mp4"}}
    raise HTTPException(status_code=502, detail="不支持的视频返回格式")
