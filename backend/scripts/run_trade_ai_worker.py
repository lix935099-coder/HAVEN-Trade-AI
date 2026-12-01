"""Process the durable Trade AI queue using the workspace runtime database role."""

import logging
from concurrent.futures import ThreadPoolExecutor
from time import sleep

from psycopg2.extensions import make_dsn

from backend.services.product_store import ProductStore
from backend.services.trade_ai_store import TradeAiStore
from backend.services.workspace_database import runtime_configuration

logger = logging.getLogger(__name__)


def serve(store):
    # The main loop can expire tasks while this worker is waiting on a provider.
    with ThreadPoolExecutor(max_workers=1) as executor:
        task = None
        while True:
            try:
                store.expire_runs()
                if task is not None and task.done():
                    finished, task = task, None
                    finished.result()
                if task is None:
                    task = executor.submit(store.process_next)
            except Exception as error:
                logger.error('Trade AI worker cycle failed with %s', type(error).__name__)
            sleep(1)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    try:
        store = TradeAiStore(ProductStore(make_dsn(**runtime_configuration())))
        store.expire_runs()
        logger.info('Trade AI worker started')
        serve(store)
    except KeyboardInterrupt:
        logger.info('Trade AI worker stopped')
