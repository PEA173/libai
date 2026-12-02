"""
Celery 配置 - 异步任务队列（高性能版）
针对 200+ 本小说批量分析优化
"""
from celery import Celery
from celery.schedules import crontab
from app.core.pipeline_config import settings

# 创建 Celery 应用
celery_app = Celery(
    "trope_pipeline",
    broker=settings.CELERY_BROKER_URL or "redis://:liz_2024_secure_redis@127.0.0.1:6379/0",
    backend=settings.CELERY_RESULT_BACKEND or "redis://:liz_2024_secure_redis@127.0.0.1:6379/0",
    include=["app.tasks.analyze_novel", "app.tasks.detect_tropes", "app.tasks.ranking_sweep", "app.tasks.collect_hot_memes", "app.tasks.summary_pipeline"]
)

# Celery 配置
celery_app.conf.update(
    # 任务序列化
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,

    # 任务路由
    task_routes={
        "app.tasks.analyze_novel.*": {"queue": "analysis"},
        "app.tasks.detect_tropes.*": {"queue": "detection"},
        "app.tasks.summary_pipeline.*": {"queue": "summary"},
    },

    # 任务执行
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # 超时提升：500万字小说需要更长时间
    task_time_limit=7200,       # 硬超时 2 小时（原 1 小时）
    task_soft_time_limit=6600,  # 软超时 110 分钟（原 50 分钟）

    # Worker 配置
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=50,  # 从 100 降到 50，更频繁重启防内存泄漏

    # 结果过期
    result_expires=86400,  # 24小时后过期

    # 任务跟踪
    task_track_started=True,
    task_send_sent_event=True,

    # Beat 调度：每日凌晨 2:00 自动触发全量扫榜
    #         每 30 分钟自动触发热梗采集
    beat_schedule={
        'daily-ranking-sweep': {
            'task': 'app.tasks.ranking_sweep.run_daily_ranking_sweep',
            'schedule': crontab(hour=2, minute=0),
            'args': (),
        },
        'hot-meme-collect': {
            'task': 'app.tasks.collect_hot_memes.run_collect_hot_memes',
            'schedule': crontab(minute='*/30'),  # 每30分钟
            'args': (),
        },
    },
)


@celery_app.task(bind=True)
def debug_task(self):
    """调试任务"""
    print(f"Request: {self.request!r}")
    return {"status": "success", "task_id": self.request.id}
