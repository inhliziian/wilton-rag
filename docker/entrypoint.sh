#!/bin/sh
# First start: build what the API needs from the committed files, the same steps (and markers) as the Makefile,
# so a corpus built by `make run` on the host is reused and the other way round (./data is mounted).
# The document texts are not in the image or the repository: they are downloaded here (~18 MB, ~2 min).
set -e
if [ ! -f data/raw/.downloaded ]; then
    echo ">> first start: downloading the council documents (data/sources.json)"
    python download.py && touch data/raw/.downloaded
fi
if [ ! -f data/chunks.jsonl ]; then
    echo ">> cleaning and chunking the documents"
    python ingest.py
fi
if [ ! -f data/index/chroma/.built ]; then
    echo ">> building the vector index from the committed embedding cache"
    python index.py && python index.py --chunks fixed && touch data/index/chroma/.built
fi
exec "$@"
