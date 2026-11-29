"""medianav/src/gltest.c under tools/cerun.py: the GL test program with libEGL.dll and libGLESv2.dll described here.

The emulated libraries answer as the unit's do on success; each test then takes one of them away or makes one call
fail, and checks what the program logs and returns. The real libraries run in the virtual unit
(test_medianav_vm.py).
"""

import importlib.util
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

MEDIANAV = Path(__file__).resolve().parents[1]
MODULE = "\\MD\\gltest.exe"
LOG = "\\MD\\gltest.log"
EGL_WIDTH, EGL_HEIGHT = 0x3057, 0x3056
EGL_ALPHA_SIZE, EGL_BLUE_SIZE, EGL_GREEN_SIZE, EGL_RED_SIZE, EGL_DEPTH_SIZE = 0x3021, 0x3022, 0x3023, 0x3024, 0x3025
GL_TRIANGLES, GL_TRIANGLE_STRIP = 4, 5
GL_FRONT, GL_BACK, GL_FRONT_AND_BACK, GL_CULL_FACE = 0x0404, 0x0405, 0x0408, 0x0B44
GL_TEXTURE_2D, GL_RGB, GL_RGBA, GL_UNSIGNED_BYTE, GL_UNSIGNED_SHORT_5_6_5 = 0x0DE1, 0x1907, 0x1908, 0x1401, 0x8363
GL_LEQUAL, GL_DEPTH_TEST, GL_NEAREST, GL_LINEAR = 0x0203, 0x0B71, 0x2600, 0x2601
GL_TEXTURE_MAG_FILTER, GL_TEXTURE_MIN_FILTER = 0x2800, 0x2801
GL_DEPTH_BUFFER_BIT, GL_COLOR_BUFFER_BIT = 0x0100, 0x4000
LCD_OVERLAY_ENABLE, OGL_PLANE = 0x229C44, 2
WM_LBUTTONDOWN, WM_QUIT = 0x0201, 0x0012
# Configs that the emulated eglChooseConfig returns, more colour bits first then fewer depth bits first, as EGL sorts
# them.
CONFIGS = {
    0xC1: {EGL_RED_SIZE: 8, EGL_GREEN_SIZE: 8, EGL_BLUE_SIZE: 8, EGL_ALPHA_SIZE: 8, EGL_DEPTH_SIZE: 16},
    0xC2: {EGL_RED_SIZE: 5, EGL_GREEN_SIZE: 6, EGL_BLUE_SIZE: 5, EGL_ALPHA_SIZE: 0, EGL_DEPTH_SIZE: 0},
    0xC0: {EGL_RED_SIZE: 5, EGL_GREEN_SIZE: 6, EGL_BLUE_SIZE: 5, EGL_ALPHA_SIZE: 0, EGL_DEPTH_SIZE: 16},
}
SCENES = (1, 2, 3, 4, 5, 6, 7)

pytestmark = pytest.mark.skipif(
    not (all(shutil.which(t) for t in ("clang-20", "lld-link-20", "llvm-dlltool-20", "make", "qemu-system-mipsel"))),
    reason="clang-20, lld-link-20, llvm-dlltool-20 or qemu-system-mipsel missing",
)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, MEDIANAV / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cerun = _load("cerun")


@pytest.fixture(scope="module")
def gltest(tmp_path_factory):
    build = tmp_path_factory.mktemp("medianav-build")
    target = f"{build}/mips/gltest.exe"
    subprocess.run(["make", "-s", "-C", str(MEDIANAV), f"BUILD={build}", target], check=True, capture_output=True)
    return Path(target)


def floats(*values):
    """Argument words of single-precision values, as the soft-float build passes them."""
    return [struct.unpack("<I", struct.pack("<f", v))[0] for v in values]


def store(value):
    """An export that writes `value` to the address in argument `index` and returns 1."""

    def answer(index):
        def call(ce, args):
            ce.gdb.write(args[index], struct.pack("<i", value))
            return 1

        return call

    return answer


def text(content):
    """An export that returns the address of a NUL-terminated string."""
    return lambda ce, args: ce.put(content.encode() + b"\0")


def info_log(content):
    """glGetShaderInfoLog / glGetProgramInfoLog: copies `content` and its length."""

    def call(ce, args):
        data = content.encode()[: args[1] - 1]
        ce.gdb.write(args[3], data + b"\0")
        if args[2]:
            ce.gdb.write(args[2], struct.pack("<i", len(data)))
        return 0

    return call


def surface_size(ce, args):
    ce.gdb.write(args[3], struct.pack("<i", {EGL_WIDTH: 800, EGL_HEIGHT: 480}[args[2]]))
    return 1


def libraries(seen):
    """libEGL.dll and libGLESv2.dll answering as on success; `seen` collects the bytes of each texture."""

    def initialize(ce, args):
        ce.gdb.write(args[1], struct.pack("<ii", 1, 4))
        ce.gdb.write(args[2], struct.pack("<i", 4))
        return 1

    def choose(ce, args):
        ce.gdb.write(args[2], struct.pack(f"<{len(CONFIGS)}I", *CONFIGS))
        ce.gdb.write(args[4], struct.pack("<i", len(CONFIGS)))
        return 1

    def config_attrib(ce, args):
        ce.gdb.write(args[3], struct.pack("<i", CONFIGS[args[1]][args[2]]))
        return 1

    def tex_image(ce, args):
        # 2 x 2 texels of the type given.
        size = 4 * (2 if args[7] == GL_UNSIGNED_SHORT_5_6_5 else 4)
        seen.setdefault("texels", []).append(ce.gdb.read(args[8], size))
        return 0

    def gen_textures(ce, args):
        ce.gdb.write(args[1], struct.pack("<I", 7))
        return 0

    egl = {
        "eglGetError": 0x3000,
        "eglGetDisplay": 1,
        "eglInitialize": initialize,
        "eglQueryString": text("ARM"),
        "eglBindAPI": 1,
        "eglChooseConfig": choose,
        "eglGetConfigAttrib": config_attrib,
        "eglCreateWindowSurface": 0x5F,
        "eglCreateContext": 0xC7,
        "eglMakeCurrent": 1,
        "eglQuerySurface": surface_size,
        "eglSwapBuffers": 1,
        "eglDestroyContext": 1,
        "eglDestroySurface": 1,
        "eglTerminate": 1,
    }
    gles = dict.fromkeys(
        [
            "glViewport",
            "glClearColor",
            "glClear",
            "glEnable",
            "glDisable",
            "glDepthFunc",
            "glDepthMask",
            "glCullFace",
            "glShaderSource",
            "glCompileShader",
            "glAttachShader",
            "glBindAttribLocation",
            "glLinkProgram",
            "glUseProgram",
            "glUniform4f",
            "glUniform1i",
            "glVertexAttribPointer",
            "glEnableVertexAttribArray",
            "glDisableVertexAttribArray",
            "glDrawArrays",
            "glBindTexture",
            "glActiveTexture",
            "glPixelStorei",
            "glTexParameteri",
            "glReadPixels",
            "glGetError",
            "glGetUniformLocation",
        ],
        0,
    )
    gles.update(
        glGetString=text("Mali-200"),
        glCreateShader=0x11,
        glCreateProgram=0x21,
        glGetShaderiv=store(1)(2),
        glGetProgramiv=store(1)(2),
        glGetShaderInfoLog=info_log(""),
        glGetProgramInfoLog=info_log(""),
        glGenTextures=gen_textures,
        glTexImage2D=tex_image,
    )
    return {"libEGL.dll": egl, "libGLESv2.dll": gles}


def run(gltest, libs, inputs=None, script=(), escapes=None):
    """gltest with the libraries given; the display driver accepts the overlay enable unless escapes says otherwise."""
    escapes = {LCD_OVERLAY_ENABLE: 1} if escapes is None else escapes
    conditions = cerun.Conditions(libraries=libs, escapes=escapes)
    report = cerun.run(gltest, list(script), MODULE, inputs, conditions=conditions)
    steps = [line.split(" ", 1)[1] for line in report.files[LOG].decode().splitlines()]
    return report, steps


def calls(report, name):
    return [args for called, args in report.library_calls if called == name]


def test_scenes_with_libraries_that_succeed(gltest):
    seen = {}
    report, steps = run(gltest, libraries(seen))
    assert report.exit_code == 0
    assert steps[:5] == ["start", "readback off", "hold off", "entry points found", "egl 1.4"]
    configs = steps.index("configs 3")
    assert steps[configs - 1] == "depth bits 16"
    assert steps[configs + 1 : configs + 3] == ["overlay 2 enable 1", "surface 800x480"]
    assert "gl renderer Mali-200" in steps
    assert [s for s in steps if s.startswith("scene ")] == [
        f"scene {n} {what}" for n in SCENES for what in ("drawn", "swapped")
    ]
    assert steps[-2:] == ["scenes done", "exit"]
    # Each program is built once.
    assert [s.split(":")[0] for s in steps if "linked" in s] == [
        "flat program linked 1",
        "textured program linked 1",
        "opaque program linked 1",
    ]
    # Soft-float arguments in integer registers, then on the stack (glUniform4f's fifth word).
    assert [args[:4] for args in calls(report, "glClearColor")] == [
        floats(0.8, 0.4, 0.2, 1.0),
        floats(0.1, 0.2, 0.6, 1.0),
        floats(0.4, 0.6, 0.8, 1.0),
        floats(0.6, 0.2, 0.4, 1.0),
        floats(0.2, 0.8, 0.6, 1.0),
        floats(0.8, 0.6, 0.4, 1.0),
        floats(0.4, 0.2, 0.6, 1.0),
    ]
    assert [args[0] for args in calls(report, "glClear")] == [GL_COLOR_BUFFER_BIT] * 3 + [
        GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT
    ] * 2 + [GL_COLOR_BUFFER_BIT] * 2
    assert [args[1:5] for args in calls(report, "glUniform4f")] == [
        floats(0.2, 0.9, 0.4, 1.0),
        floats(1.0, 0.25, 0.0, 1.0),
        floats(0.0, 0.75, 0.0, 1.0),
        floats(1.0, 1.0, 1.0, 1.0),
        floats(0.125, 0.5, 1.0, 1.0),
        floats(0.375, 0.625, 0.875, 1.0),
    ]
    # Scene 6: one strip of 200 slices, 402 vertices. Scene 7: three draws of two quads, two triangles each.
    assert [args[:3] for args in calls(report, "glDrawArrays")] == [[GL_TRIANGLES, 0, 3]] + [
        [GL_TRIANGLE_STRIP, 0, 4]
    ] * 6 + [[GL_TRIANGLE_STRIP, 0, 402]] + [[GL_TRIANGLES, 0, 12]] * 3
    pointers = calls(report, "glVertexAttribPointer")
    assert [args[:5] for args in pointers] == [
        [0, 2, 0x1406, 0, 8],
        [0, 2, 0x1406, 0, 16],
        [1, 2, 0x1406, 0, 16],
        *[[0, 3, 0x1406, 0, 12]] * 4,
        [0, 2, 0x1406, 0, 16],
        [1, 2, 0x1406, 0, 16],
        [0, 2, 0x1406, 0, 8],
        *[[0, 2, 0x1406, 0, 16], [1, 2, 0x1406, 0, 16]] * 3,
    ]
    assert all(pointers[i + 1][5] == pointers[i][5] + 8 for i in (1, 7, 10, 12, 14))
    # Scene 7's three draws: 12 vertices of 16 bytes each, one after the other in the program's data.
    assert [pointers[i][5] - pointers[10][5] for i in (10, 12, 14)] == [0, 192, 384]
    # Scene 4: depth test LEQUAL, the two far quads writing their depth, the last two not. Scene 7: face culling, back
    # faces, front faces, then both; the default side set back before the end.
    assert [args[0] for args in calls(report, "glEnable")] == [GL_DEPTH_TEST, GL_CULL_FACE]
    assert [args[0] for args in calls(report, "glDisable")] == [GL_DEPTH_TEST, GL_CULL_FACE]
    assert [args[0] for args in calls(report, "glCullFace")] == [GL_BACK, GL_FRONT, GL_FRONT_AND_BACK, GL_BACK]
    assert [args[0] for args in calls(report, "glDepthFunc")] == [GL_LEQUAL]
    assert [args[0] for args in calls(report, "glDepthMask")] == [1, 0, 1]
    assert [args[1:3] for args in calls(report, "glTexParameteri") if args[1] in (0x2800, 0x2801)] == [
        [GL_TEXTURE_MIN_FILTER, GL_NEAREST],
        [GL_TEXTURE_MAG_FILTER, GL_NEAREST],
        [GL_TEXTURE_MIN_FILTER, GL_LINEAR],
        [GL_TEXTURE_MAG_FILTER, GL_LINEAR],
        [GL_TEXTURE_MIN_FILTER, GL_NEAREST],
        [GL_TEXTURE_MAG_FILTER, GL_NEAREST],
    ]
    rgba = bytes([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255])
    assert seen["texels"] == [rgba, rgba, struct.pack("<4H", 0xF800, 0x07E0, 0x001F, 0xF81F)]
    assert [args[:8] for args in calls(report, "glTexImage2D")] == [
        [GL_TEXTURE_2D, 0, GL_RGBA, 2, 2, 0, GL_RGBA, GL_UNSIGNED_BYTE]
    ] * 2 + [[GL_TEXTURE_2D, 0, GL_RGB, 2, 2, 0, GL_RGB, GL_UNSIGNED_SHORT_5_6_5]]
    # The exact 5-6-5 config with a depth buffer, after the 8-8-8-8 one and the 5-6-5 one without depth.
    assert [args[:2] for args in calls(report, "eglCreateWindowSurface")] == [[1, 0xC0]]
    assert [args[:2] for args in calls(report, "eglCreateContext")] == [[1, 0xC0]]
    assert report.escapes == [(LCD_OVERLAY_ENABLE, struct.pack("<I", OGL_PLANE))]
    assert report.calls.index("eglMakeCurrent") < report.calls.index("ExtEscape") < report.calls.index("eglSwapBuffers")
    assert report.calls.count("GetDC") == report.calls.count("ReleaseDC")
    assert len(calls(report, "eglSwapBuffers")) == len(SCENES)
    assert not calls(report, "glReadPixels")
    assert report.calls.count("FreeLibrary") == 2
    assert report.calls.index("eglTerminate") < report.calls.index("DestroyWindow")


def test_readback_writes_each_scene_beside_the_program(gltest):
    def centre(ce, args):
        width, height, pixels = args[2], args[3], args[6]
        ce.gdb.write(pixels + (height // 2 * width + width // 2) * 4, bytes([0x12, 0x34, 0x56, 0xFF]))
        return 0

    libs = libraries({})
    libs["libGLESv2.dll"]["glReadPixels"] = centre
    report, steps = run(gltest, libs, {"\\MD\\gltest.readback": b""})
    assert report.exit_code == 0
    assert steps[1] == "readback on"
    assert [s for s in steps if "centre" in s] == [f"scene {n} centre 123456ff" for n in SCENES]
    assert steps.index("scene 1 centre 123456ff") < steps.index("scene 1 swapped")
    for n in SCENES:
        assert len(report.files[f"\\MD\\scene-{n}.rgba"]) == 800 * 480 * 4
    assert [args[:6] for args in calls(report, "glReadPixels")] == [[0, 0, 800, 480, 0x1908, 0x1401]] * len(SCENES)


def test_readback_that_cannot_be_written_is_logged_and_the_scenes_go_on(gltest):
    conditions = cerun.Conditions(
        libraries=libraries({}), write_limit=("\\MD", 800 * 480 * 4 + 60000), escapes={LCD_OVERLAY_ENABLE: 1}
    )
    report = cerun.run(gltest, [], MODULE, {"\\MD\\gltest.readback": b""}, conditions=conditions)
    steps = [line.split(" ", 1)[1] for line in report.files[LOG].decode().splitlines()]
    assert report.exit_code == 0
    assert steps.count("readback: write failed") == len(SCENES) - 1
    assert steps.index("readback: write failed") > steps.index("scene 2 drawn")
    assert len(report.files["\\MD\\scene-1.rgba"]) == 800 * 480 * 4
    assert report.files["\\MD\\scene-2.rgba"] == b""
    assert steps[-2:] == ["scenes done", "exit"]


def test_missing_library(gltest):
    report, steps = run(gltest, {"libEGL.dll": libraries({})["libEGL.dll"]})
    assert report.exit_code == 2
    assert steps[-1] == "LoadLibraryW libGLESv2.dll failed, error 126"
    assert "CreateWindowExW" not in report.calls
    assert report.calls.count("FreeLibrary") == 1


def test_missing_export(gltest):
    libs = libraries({})
    del libs["libGLESv2.dll"]["glReadPixels"]
    report, steps = run(gltest, libs)
    assert report.exit_code == 2
    assert steps[-1] == "missing export glReadPixels"
    assert report.calls.count("FreeLibrary") == 2


def test_egl_that_refuses_to_start(gltest):
    libs = libraries({})
    libs["libEGL.dll"].update(eglInitialize=0, eglGetError=0x3001)
    report, steps = run(gltest, libs)
    assert report.exit_code == 3
    assert steps[-3:] == ["eglInitialize failed, egl error 0x3001", "failed", "exit"]
    assert "eglTerminate" in report.calls and "DestroyWindow" in report.calls
    assert not calls(report, "glClear")


@pytest.mark.parametrize(
    ("export", "answer", "last"),
    [
        ("eglGetDisplay", 0, "eglGetDisplay failed, egl error 0x3000"),
        ("eglBindAPI", 0, "eglBindAPI failed, egl error 0x3000"),
        ("eglChooseConfig", 0, "eglChooseConfig failed, egl error 0x3000"),
        ("eglCreateWindowSurface", 0, "eglCreateWindowSurface failed, egl error 0x3000"),
        ("eglCreateContext", 0, "eglCreateContext failed, egl error 0x3000"),
        ("eglMakeCurrent", 0, "eglMakeCurrent failed, egl error 0x3000"),
    ],
)
def test_each_egl_step_that_fails_is_logged(gltest, export, answer, last):
    libs = libraries({})
    libs["libEGL.dll"][export] = answer
    report, steps = run(gltest, libs)
    assert report.exit_code == 3
    assert steps[-3] == last


def test_shader_that_does_not_compile(gltest):
    libs = libraries({})
    libs["libGLESv2.dll"].update(glGetShaderiv=store(0)(2), glGetShaderInfoLog=info_log("0:1: S0001: syntax error"))
    report, steps = run(gltest, libs)
    assert report.exit_code == 4
    assert "scene 1 swapped" in steps
    assert "vertex shader compiled 0: 0:1: S0001: syntax error" in steps
    assert "scene 2 drawn" not in steps


def test_program_that_does_not_link(gltest):
    libs = libraries({})
    libs["libGLESv2.dll"].update(glGetProgramiv=store(0)(2), glGetProgramInfoLog=info_log("L0001 varyings"))
    report, steps = run(gltest, libs)
    assert report.exit_code == 4
    assert "flat program linked 0: L0001 varyings" in steps


def test_gl_error_and_failed_swap(gltest):
    libs = libraries({})
    libs["libGLESv2.dll"]["glGetError"] = 0x505
    report, steps = run(gltest, libs)
    assert (report.exit_code, steps[-3]) == (4, "scene 1 drawn: gl error 0x505")
    libs = libraries({})
    libs["libEGL.dll"].update(eglSwapBuffers=0, eglGetError=0x300D)
    report, steps = run(gltest, libs)
    assert (report.exit_code, steps[-3]) == (4, "eglSwapBuffers failed, egl error 0x300d")


@pytest.mark.parametrize("config", [0xC1, 0xC2])
def test_no_5_6_5_config_with_depth(gltest, config):
    """Every config 8-8-8-8, or every config 5-6-5 without a depth buffer: no surface."""
    libs = libraries({})
    libs["libEGL.dll"]["eglGetConfigAttrib"] = lambda ce, args: (
        ce.gdb.write(args[3], struct.pack("<i", CONFIGS[config][args[2]])) or 1
    )
    report, steps = run(gltest, libs)
    assert report.exit_code == 3
    assert steps[-4:] == ["configs 3", "no 5-6-5 config with depth", "failed", "exit"]
    assert "depth bits 16" not in steps
    assert not calls(report, "eglCreateWindowSurface")


def test_overlay_that_the_display_driver_refuses_is_logged_and_the_scenes_go_on(gltest):
    report, steps = run(gltest, libraries({}), escapes={})
    assert report.exit_code == 0
    assert "overlay 2 enable 0" in steps and steps[-2:] == ["scenes done", "exit"]


def test_hold_waits_for_a_tap_after_each_swap(gltest):
    taps = [(WM_LBUTTONDOWN, 1, (240 << 16) | 400)] * len(SCENES)
    report, steps = run(gltest, libraries({}), {"\\MD\\gltest.hold": b""}, taps)
    assert report.exit_code == 0
    assert steps[2] == "hold on"
    assert [s for s in steps if s.startswith("scene ") and not s.endswith("drawn")] == [
        f"scene {n} {what}" for n in SCENES for what in ("swapped", "held")
    ]
    assert steps[-2:] == ["scenes done", "exit"]


def test_hold_ends_when_the_message_queue_does(gltest):
    script = [(WM_LBUTTONDOWN, 1, 0), (WM_QUIT, 0, 0)]
    report, steps = run(gltest, libraries({}), {"\\MD\\gltest.hold": b""}, script)
    assert report.exit_code == 4
    assert steps[-4:] == ["scene 2 held", "hold: message queue ended", "failed", "exit"]
    assert "scene 3 drawn" not in steps
