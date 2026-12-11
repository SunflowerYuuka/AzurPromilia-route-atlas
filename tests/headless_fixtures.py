"""Headless fixture base and widget factories. Never creates a Tk interpreter."""
import _tkinter

_ORIGINAL_CREATE = None


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def setUpModule():
    global _ORIGINAL_CREATE
    _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def tearDownModule():
    _tkinter.create = _ORIGINAL_CREATE
