


class LockedError(Exception):
    


class KVStore:
    def __init__(self, path):
        raise NotImplementedError

    def put(self, key, value):
        raise NotImplementedError

    def get(self, key):
        raise NotImplementedError

    def delete(self, key):
        raise NotImplementedError

    def write_batch(self, ops):
        raise NotImplementedError

    def scan(self, start=None, end=None, limit=None):
        raise NotImplementedError

    def compact(self):
        raise NotImplementedError

    def __len__(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
