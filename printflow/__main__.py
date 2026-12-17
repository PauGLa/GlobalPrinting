import argparse
import logging

import uvicorn

from .app import create_app
from .config import load_config


def main():
    ap = argparse.ArgumentParser(description="PrintFlow: gestor de impresión 3D")
    ap.add_argument("--config", default=None, help="ruta a config.yaml")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)
    uvicorn.run(create_app(cfg), host=cfg.server["host"], port=int(cfg.server["port"]))


if __name__ == "__main__":
    main()
