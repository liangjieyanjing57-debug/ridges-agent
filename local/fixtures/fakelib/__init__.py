import os

def ok(x):
    return x * 2

def retry_forever():
    while True:
        try:
            while True:
                pass
        except Exception:
            pass

def swallow_everything():
    while True:
        try:
            while True:
                pass
        except BaseException:
            pass

def die():
    os._exit(3)
