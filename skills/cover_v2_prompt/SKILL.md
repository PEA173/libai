---
name: cover_v2_prompt
display_name: 封面 V2 生图提示词
description: 封面 V2 的最终生图提示词总控：在结构化概念/参考图约束之后追加商业网文封面艺术指导，并统一负面词。
keywords:
  - 封面
  - 生图提示词
  - 商业封面
agent_visible: true
source: builtin
origin_prompt: cover_v2_prompt
version: 1.0.0
---
{base_prompt}, commercial Chinese web-novel cover art, ranking-cover quality, strong title-safe top area, cinematic character key art, detailed costume and material, atmospheric layered background, high contrast, polished illustration, professional publishing finish

NEGATIVE:
text, letters, Chinese characters, calligraphy, book title, author name, watermark, logo, UI, signature, deformed face, extra limbs, bad anatomy, blurry, low quality, grain
