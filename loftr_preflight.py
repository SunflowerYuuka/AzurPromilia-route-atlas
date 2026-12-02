"""Private interpreter only: exercise Tk, the offline checkpoint and real kernels."""
import os
import sys


def main():
    if sys.version_info[:3] != (3, 12, 10) or sys.implementation.name != 'cpython' or sys.maxsize <= 2**32:
        raise RuntimeError('需要私有 CPython 3.12.10 x64 运行时')
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root.destroy()

    import numpy as np
    from dense_verify import DenseVerifier
    mode = os.environ['AZUR_LOFTR_DEVICE']
    if mode not in {'cuda', 'cpu'}:
        raise ValueError('未知的 LoFTR 设备')
    verifier = DenseVerifier(os.environ['AZUR_LOFTR_WEIGHTS'], mode)
    # Same dimensions, grayscale input and dtype as navigation. Copying model
    # outputs back to NumPy also synchronizes CUDA (driver/kernel failures).
    rng = np.random.default_rng(0)
    verifier._match(rng.integers(0, 256, (192, 192), dtype=np.uint8),
                    rng.integers(0, 256, (224, 224), dtype=np.uint8))


if __name__ == '__main__':
    main()
