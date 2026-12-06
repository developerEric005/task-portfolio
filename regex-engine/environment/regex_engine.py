
IGNORECASE = I = 2
MULTILINE = M = 8
DOTALL = S = 16


class error(Exception):
    

 class Match:
    def group(self, *groups):
        raise NotImplementedError

    def groups(self, default=None):
        raise NotImplementedError

    def groupdict(self, default=None):
        raise NotImplementedError

    def start(self, group=0):
        raise NotImplementedError

    def end(self, group=0):
        raise NotImplementedError

    def span(self, group=0):
        raise NotImplementedError


class Pattern:
    def match(self, string, pos=0):
        raise NotImplementedError

    def search(self, string, pos=0):
        raise NotImplementedError

    def fullmatch(self, string, pos=0):
        raise NotImplementedError

    def findall(self, string, pos=0):
        raise NotImplementedError


def compile(pattern, flags=0):
    raise NotImplementedError
