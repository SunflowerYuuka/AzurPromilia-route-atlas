# LoFTR checkpoint notice

The `loftr_outdoor.ckpt` model file is not included in this repository. The installer is configured to fetch it from the immutable Hugging Face repository revision below and verify its Git LFS object digest before use.

- Repository: [kornia/loftr](https://huggingface.co/kornia/loftr)
- Revision: `ccc5764ce31dc3f36622379a598f7bea239e2e44`
- [Pinned file](https://huggingface.co/kornia/loftr/blob/ccc5764ce31dc3f36622379a598f7bea239e2e44/loftr_outdoor.ckpt): `loftr_outdoor.ckpt` (Git LFS pointer blob `5489b4591d3b92e11b680de636c701fa79762152`).
- SHA-256: `21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec`
- Size: 46,341,978 bytes
- Model card declares MIT; inspect upstream card and repository terms before redistribution.

This notice records provenance and integrity, not a separate grant of rights. No user recordings or route data are included or required by the dependency lock.

## Downloaded runtime dependencies

The [lock](../../requirements-loftr-win.txt) identifies each upstream binary by URL, size and SHA-256. These files are not release assets. Keep the original license files, notices and wheel metadata when installing them.

| Distribution | Licensing evidence in the downloaded distribution |
|---|---|
| CPython | `LICENSE.txt` covers Python and third-party notices. The embedded package lacks Tcl/Tk. |
| PyTorch | `dist-info/licenses/LICENSE` and nested third-party licenses. The PyTorch license does not establish rights for all DLLs. |
| Kornia, kornia-rs | Apache-2.0 in both wheel metadata and packaged licenses. |
| NumPy | BSD license plus bundled library notices in `dist-info/LICENSE.txt` (including OpenBLAS and runtime exceptions). |
| opencv-python | Wrapper MIT; OpenCV Apache-2.0; retain `LICENSE-3RD-PARTY.txt`, including FFmpeg LGPL terms. |
| Pillow | MIT-CMU plus component notices in wheel license. |
| packaging | Dual Apache/BSD; both texts included. |
| filelock, typing-extensions, setuptools | Unlicense, PSF-2.0, MIT respectively; setuptools also contains vendored distributions with separate notices. |
| SymPy, mpmath, NetworkX, Jinja2, MarkupSafe, fsspec | BSD-family terms; preserve each wheel's own license. |

**NVIDIA binary review required.** The verified Windows torch wheel contains these `torch/lib` files: `cublas64_12.dll`, `cublasLt64_12.dll`, `cudart64_12.dll`, `cudnn64_9.dll`, `cudnn_adv64_9.dll`, `cudnn_cnn64_9.dll`, `cudnn_engines_precompiled64_9.dll`, `cudnn_engines_runtime_compiled64_9.dll`, `cudnn_graph64_9.dll`, `cudnn_heuristic64_9.dll`, `cudnn_ops64_9.dll`, `cufft64_11.dll`, `cufftw64_11.dll`, `cupti64_2024.3.2.dll`, `curand64_10.dll`, `cusolver64_11.dll`, `cusolverMg64_11.dll`, `cusparse64_12.dll`, `nvJitLink_120_0.dll`, `nvToolsExt64_1.dll`, `nvperf_host.dll`, `nvrtc-builtins64_126.dll`, `nvrtc64_120_0.alt.dll`, `nvrtc64_120_0.dll`. We did not establish a redistribution grant for these binaries from the wheel's license metadata. The NVTX and cuDNN frontend source notices are not blanket licenses for the runtime DLLs. Before any rehosting or bundling, review the applicable [CUDA 12.6 EULA and redistributables list](https://docs.nvidia.com/cuda/archive/12.6.3/eula/index.html), cuDNN terms and any separate profiler/tool licenses for the exact binaries. No driver is distributed.
