"""Processing of the conversion queue (recipe imports via URL/text/photo)."""

import logging
import threading

from . import importer
from .store import Store

log = logging.getLogger("feed_me.queue")


def run_one(store: Store, model: str | None = None, llm_call=None, cfg=None, agent_runner=None) -> dict | None:
    """Pop and process a single pending item.  Returns the item, or None if the queue was empty."""
    item = store.claim_next()
    if item is None:
        return None
    log.info("queue pop #%d %s from %s", item["id"], item["kind"], item["user"])
    try:
        result = importer.process(store, item, model, llm_call, cfg, agent_runner)
    except Exception as exc:  # any failure is reported on the item, never fatal
        log.warning("queue #%d failed: %s", item["id"], exc)
        log.debug("queue #%d traceback", item["id"], exc_info=True)
        store.finish(item["id"], False, error=f"{type(exc).__name__}: {exc}")
        item["status"] = "failed"
    else:
        store.finish(item["id"], True, result)
        item["status"], item["result"] = "done", result
    return item


def run_pending(store: Store, model: str | None = None, llm_call=None, limit: int | None = None, cfg=None, agent_runner=None) -> list[dict]:
    """Drain the queue (or up to ``limit`` items)."""
    done = []
    while limit is None or len(done) < limit:
        item = run_one(store, model, llm_call, cfg, agent_runner)
        if item is None:
            break
        done.append(item)
    return done


def auto_enabled(store: Store, default: bool) -> bool:
    return bool(store.get_setting("queue_auto", default))


class Worker(threading.Thread):
    """Background thread run by ``feed-me serve``; honours the runtime auto switch."""

    def __init__(self, store: Store, cfg):
        super().__init__(name="feed-me-queue", daemon=True)
        self.store, self.cfg = store, cfg
        self.stop_event = threading.Event()

    def run(self):
        log.info("queue worker started (auto=%s)", auto_enabled(self.store, self.cfg.queue_auto))
        while not self.stop_event.wait(self.cfg.queue_poll):
            try:
                if auto_enabled(self.store, self.cfg.queue_auto):
                    run_pending(self.store, self.cfg.llm_model, cfg=self.cfg)
            except Exception:
                log.exception("queue worker error")

    def stop(self):
        self.stop_event.set()
