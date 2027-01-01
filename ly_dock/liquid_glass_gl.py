"""OpenGL GLSL Liquid Glass Optical Shader Renderer (Zero PyOpenGL dependency)."""

from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_float, c_int, c_uint, c_void_p
import time
from typing import Optional, Tuple

from PySide6.QtCore import QRectF
from PySide6.QtGui import QOpenGLFunctions
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram

# Native Windows OpenGL 1.1 constants & bindings (present on 100% of Windows OS installs)
GL_COLOR_BUFFER_BIT = 0x00004000
GL_TRIANGLE_STRIP = 0x0005
GL_DEPTH_TEST = 0x0B71
GL_BLEND = 0x0BE2
GL_ONE = 1
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_TEXTURE_2D = 0x0DE1
GL_UNPACK_ALIGNMENT = 0x0CF5
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_FLOAT = 0x1406
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_LINEAR = 0x2601
GL_CLAMP_TO_EDGE = 0x812F
GL_TEXTURE0 = 0x84C0
GL_TEXTURE1 = 0x84C1

BACKDROP_CROSSFADE_SEC = 0.14

_gl = ctypes.WinDLL("opengl32")
_gl.glViewport.argtypes = [c_int, c_int, c_int, c_int]
_gl.glClearColor.argtypes = [c_float, c_float, c_float, c_float]
_gl.glClear.argtypes = [c_uint]
_gl.glEnable.argtypes = [c_uint]
_gl.glDisable.argtypes = [c_uint]
_gl.glBlendFunc.argtypes = [c_uint, c_uint]
_gl.glGenTextures.argtypes = [c_int, POINTER(c_uint)]
_gl.glDeleteTextures.argtypes = [c_int, POINTER(c_uint)]
_gl.glBindTexture.argtypes = [c_uint, c_uint]
_gl.glTexParameteri.argtypes = [c_uint, c_uint, c_int]
_gl.glPixelStorei.argtypes = [c_uint, c_int]
_gl.glTexImage2D.argtypes = [c_uint, c_int, c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p]
_gl.glTexSubImage2D.argtypes = [c_uint, c_int, c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p]
_gl.glDrawArrays.argtypes = [c_uint, c_int, c_int]


def gl_clear_transparent(width: int, height: int) -> None:
    _gl.glViewport(0, 0, max(1, int(width)), max(1, int(height)))
    _gl.glClearColor(0.0, 0.0, 0.0, 0.0)
    _gl.glClear(GL_COLOR_BUFFER_BIT)


def create_gl_texture_2d() -> int:
    tex = c_uint(0)
    _gl.glGenTextures(1, byref(tex))
    tid = int(tex.value)
    if tid:
        _gl.glBindTexture(GL_TEXTURE_2D, tid)
        _gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        _gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        _gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        _gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        _gl.glBindTexture(GL_TEXTURE_2D, 0)
    return tid


def upload_bgra_to_gl_tex(tex_id: int, cur_w: int, cur_h: int, raw_bgra: bytes, width: int, height: int) -> Tuple[int, int]:
    _gl.glBindTexture(GL_TEXTURE_2D, tex_id)
    _gl.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
    ptr = ctypes.c_char_p(raw_bgra)
    if int(width) != cur_w or int(height) != cur_h:
        _gl.glTexImage2D(
            GL_TEXTURE_2D, 0, GL_RGBA, int(width), int(height), 0,
            GL_RGBA, GL_UNSIGNED_BYTE, ctypes.cast(ptr, c_void_p),
        )
        cur_w, cur_h = int(width), int(height)
    else:
        _gl.glTexSubImage2D(
            GL_TEXTURE_2D, 0, 0, 0, int(width), int(height),
            GL_RGBA, GL_UNSIGNED_BYTE, ctypes.cast(ptr, c_void_p),
        )
    _gl.glBindTexture(GL_TEXTURE_2D, 0)
    return cur_w, cur_h


VERTEX_SHADER_SRC = """
#version 120
attribute vec2 a_pos;
varying vec2 v_ndc;

void main() {
    v_ndc = a_pos;
    gl_Position = vec4(a_pos, 0.0, 1.0);
}
"""

FRAGMENT_SHADER_SRC = """
#version 120
varying vec2 v_ndc;

uniform sampler2D u_backdrop;
uniform sampler2D u_backdrop_prev;
uniform float u_backdrop_mix;     // 0.0..1.0 temporal dual-texture crossfade
uniform float u_master_alpha;     // 0.0..1.0 smooth slide-hide opacity
uniform int u_has_backdrop;
uniform vec2 u_win_size;          // Window size in physical pixels (w, h)
uniform vec4 u_capsule_rect;      // Capsule (x, y, w, h) in physical top-down window pixels
uniform vec4 u_capture_rect;      // Captured desktop rect (x, y, w, h) in physical top-down window pixels
uniform float u_radius;           // Capsule corner radius in physical pixels
uniform float u_refraction_px;    // Edge lens displacement in pixels (0..36)
uniform float u_aberration;       // Chromatic aberration factor (0..1)
uniform float u_blur_px;          // Optical blur radius in texture pixels
uniform float u_saturation;       // Saturation multiplier (e.g. 1.8)
uniform float u_tint_opacity;     // Glass tint alpha (0.04..0.80)
uniform int u_light_theme;        // 0 = dark crystal, 1 = light ice crystal
uniform vec2 u_mouse_norm;        // Normalized mouse offset (-1..+1, -1..+1) relative to capsule

float sdRoundedBox(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

vec3 sampleBlurredBGR(sampler2D tex, vec2 uv, vec2 texel, float blurRadius) {
    vec2 c_uv = clamp(uv, vec2(0.002), vec2(0.998));
    if (blurRadius <= 0.35) {
        return texture2D(tex, c_uv).bgr;
    }
    // 25-tap Golden-Angle Vogel Disk Gaussian filter for wide, creamy, artifact-free frosted glass
    vec3 acc = texture2D(tex, c_uv).bgr * 1.15;
    float wsum = 1.15;

    for (int i = 0; i < 24; i++) {
        float fi = float(i);
        float frac = (fi + 0.5) / 24.0;
        float rad = sqrt(frac) * blurRadius;
        float ang = fi * 2.39996323;
        vec2 offset = vec2(cos(ang), sin(ang)) * texel * rad;
        float w = exp(-frac * 1.85);
        acc += texture2D(tex, clamp(c_uv + offset, vec2(0.002), vec2(0.998))).bgr * w;
        wsum += w;
    }
    return acc / wsum;
}

vec3 sampleBackdropSmooth(vec2 uv, vec2 texel, float blurRadius) {
    vec3 curr = sampleBlurredBGR(u_backdrop, uv, texel, blurRadius);
    if (u_backdrop_mix >= 0.999) {
        return curr;
    }
    vec3 prev = sampleBlurredBGR(u_backdrop_prev, uv, texel, blurRadius);
    return mix(prev, curr, u_backdrop_mix);
}

void main() {
    vec2 frag_px = vec2(
        (v_ndc.x * 0.5 + 0.5) * u_win_size.x,
        (0.5 - v_ndc.y * 0.5) * u_win_size.y
    );

    vec2 cap_half = 0.5 * u_capsule_rect.zw;
    vec2 cap_center = u_capsule_rect.xy + cap_half;
    float r = min(u_radius, min(cap_half.x, cap_half.y));
    vec2 p = frag_px - cap_center;

    float dist = sdRoundedBox(p, cap_half, r);

    float dist_sh1 = sdRoundedBox(p - vec2(0.0, 4.5), cap_half, r);
    float dist_sh2 = sdRoundedBox(p - vec2(0.0, 1.5), cap_half, r);
    float shadow_a = exp(-max(dist_sh1, 0.0) * 0.19) * 0.24 + exp(-max(dist_sh2, 0.0) * 0.55) * 0.14;

    float glass_cov = 1.0 - smoothstep(-0.65, 0.65, dist);

    if (glass_cov <= 0.002) {
        float sa = shadow_a * (1.0 - glass_cov) * u_master_alpha;
        gl_FragColor = vec4(0.0, 0.0, 0.0, sa);
        return;
    }

    float eps = 1.0;
    vec2 sdf_grad = vec2(
        sdRoundedBox(p + vec2(eps, 0.0), cap_half, r) - sdRoundedBox(p - vec2(eps, 0.0), cap_half, r),
        sdRoundedBox(p + vec2(0.0, eps), cap_half, r) - sdRoundedBox(p - vec2(0.0, eps), cap_half, r)
    );
    float glen = length(sdf_grad);
    vec2 normal2d = (glen > 0.0001) ? (sdf_grad / glen) : vec2(0.0, -1.0);

    float bevel_zone = clamp(min(cap_half.x, cap_half.y) * 0.92, 20.0, 54.0);
    float edge_factor = 1.0 - smoothstep(0.0, bevel_zone, -dist);
    float lens_curve = edge_factor * edge_factor * (3.0 - 2.0 * edge_factor);
    float refr_ratio = clamp(u_refraction_px / 72.0, 0.0, 1.0);

    vec3 glass_rgb;
    if (u_has_backdrop == 1 && u_capture_rect.z > 4.0 && u_capture_rect.w > 4.0) {
        vec2 texel = 1.0 / u_capture_rect.zw;
        vec2 dome_shift = p * (refr_ratio * 0.15 * (1.0 - edge_factor * 0.45));
        float disp = lens_curve * u_refraction_px;
        float prism_px = (disp * 0.42 + (0.28 + 0.72 * lens_curve) * 18.0) * u_aberration;

        vec2 base_px = frag_px - dome_shift - normal2d * disp;
        vec2 px_r = base_px - normal2d * prism_px;
        vec2 px_g = base_px;
        vec2 px_b = base_px + normal2d * prism_px;

        vec2 uv_r = (px_r - u_capture_rect.xy) / u_capture_rect.zw;
        vec2 uv_g = (px_g - u_capture_rect.xy) / u_capture_rect.zw;
        vec2 uv_b = (px_b - u_capture_rect.xy) / u_capture_rect.zw;

        float eff_blur = u_blur_px * (1.0 - 0.28 * lens_curve * refr_ratio);
        float cr = sampleBackdropSmooth(uv_r, texel, eff_blur).r;
        float cg = sampleBackdropSmooth(uv_g, texel, eff_blur).g;
        float cb = sampleBackdropSmooth(uv_b, texel, eff_blur).b;
        vec3 refracted = vec3(cr, cg, cb);

        float luma = dot(refracted, vec3(0.299, 0.587, 0.114));
        glass_rgb = clamp(mix(vec3(luma), refracted, u_saturation), 0.0, 1.0);
    } else {
        glass_rgb = (u_light_theme == 1) ? vec3(0.90, 0.93, 0.98) : vec3(0.13, 0.15, 0.21);
    }

    vec3 dark_tint = mix(vec3(0.06, 0.07, 0.11), vec3(0.15, 0.17, 0.24), u_tint_opacity);
    vec3 tint_col = (u_light_theme == 1) ? vec3(0.95, 0.97, 1.0) : dark_tint;
    glass_rgb = mix(glass_rgb, tint_col, u_tint_opacity);

    float rel_y = clamp((frag_px.y - u_capsule_rect.y) / max(1.0, u_capsule_rect.w), 0.0, 1.0);
    float top_sheen = pow(1.0 - rel_y, 2.2) * ((u_light_theme == 1 ? 0.18 : 0.11) + u_tint_opacity * 0.08);
    glass_rgb += vec3(top_sheen);
    glass_rgb += vec3(lens_curve * (0.015 + 0.18 * refr_ratio));

    float ang = radians(135.0 + u_mouse_norm.x * 36.0);
    vec2 light_dir = vec2(cos(ang), sin(ang));
    float dir_spec = pow(abs(dot(normal2d, light_dir)), 1.6);
    float top_bias = clamp(-normal2d.y * 0.45 + 0.55, 0.2, 1.0);

    float rim_band = smoothstep(-2.6, -0.8, dist) * (1.0 - smoothstep(-0.1, 0.7, dist));
    if (u_aberration > 0.01) {
        vec3 prism_rim = vec3(
            max(0.0, -normal2d.x * 0.7 - normal2d.y * 0.5),
            0.12,
            max(0.0, normal2d.x * 0.7 + normal2d.y * 0.5)
        ) * (rim_band * u_aberration * 0.52);
        glass_rgb = clamp(glass_rgb + prism_rim, 0.0, 1.0);
    }
    float rim_strength = rim_band * (0.20 + 0.16 * refr_ratio + 0.64 * dir_spec * top_bias);
    glass_rgb = mix(glass_rgb, vec3(1.0), clamp(rim_strength, 0.0, 0.93));

    float glass_alpha = (u_has_backdrop == 1) ? 0.985 : clamp(u_tint_opacity * 0.92 + 0.14, 0.18, 0.96);
    float out_a = (glass_cov * glass_alpha + (1.0 - glass_cov) * shadow_a) * u_master_alpha;
    vec3 out_premult = glass_rgb * (glass_cov * glass_alpha * u_master_alpha);

    gl_FragColor = vec4(out_premult, out_a);
}
"""


class LiquidGlassGLRenderer:
    """Self-contained OpenGL 2.1+ shader & backdrop texture renderer."""

    def __init__(self) -> None:
        self._program: Optional[QOpenGLShaderProgram] = None
        self._vbo: Optional[QOpenGLBuffer] = None
        self._glf: Optional[QOpenGLFunctions] = None
        self._ulocs: dict[str, int] = {}
        self._tex_id: int = 0
        self._tex_w: int = 0
        self._tex_h: int = 0
        self._tex_prev: int = 0
        self._tex_prev_w: int = 0
        self._tex_prev_h: int = 0
        self._has_texture: bool = False
        self._has_prev_texture: bool = False
        self._backdrop_mix: float = 1.0
        self._fade_start_ts: float = 0.0
        self._pending_frame: Optional[Tuple[bytes, int, int]] = None
        self._initialized: bool = False
        self._failed: bool = False

    @property
    def is_ready(self) -> bool:
        return self._initialized and not self._failed and self._program is not None and self._vbo is not None

    @property
    def has_backdrop(self) -> bool:
        return self._has_texture

    @property
    def is_backdrop_fading(self) -> bool:
        return (self._backdrop_mix < 0.999) or (self._pending_frame is not None)

    def initialize(self) -> bool:
        if self._initialized:
            return self.is_ready
        self._initialized = True
        try:
            glf = QOpenGLFunctions()
            glf.initializeOpenGLFunctions()
            self._glf = glf

            prog = QOpenGLShaderProgram()
            if not prog.addShaderFromSourceCode(QOpenGLShader.Vertex, VERTEX_SHADER_SRC):
                self._failed = True
                return False
            if not prog.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAGMENT_SHADER_SRC):
                self._failed = True
                return False
            if not prog.link():
                self._failed = True
                return False
            self._program = prog
            for uname in (
                "u_backdrop",
                "u_backdrop_prev",
                "u_backdrop_mix",
                "u_master_alpha",
                "u_has_backdrop",
                "u_win_size",
                "u_capsule_rect",
                "u_capture_rect",
                "u_radius",
                "u_refraction_px",
                "u_aberration",
                "u_blur_px",
                "u_saturation",
                "u_tint_opacity",
                "u_light_theme",
                "u_mouse_norm",
            ):
                self._ulocs[uname] = prog.uniformLocation(uname)

            vbo = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
            if not vbo.create():
                self._failed = True
                return False
            vbo.bind()
            quad_verts = (c_float * 8)(-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0)
            vbo.allocate(bytes(quad_verts), ctypes.sizeof(quad_verts))
            vbo.release()
            self._vbo = vbo

            self._tex_id = create_gl_texture_2d()
            self._tex_prev = create_gl_texture_2d()
            return bool(self._tex_id and self._tex_prev)
        except Exception:
            self._failed = True
            return False

    def upload_backdrop_bgra(self, raw_bgra: bytes, width: int, height: int, snap_immediate: bool = False) -> bool:
        """Upload desktop backdrop frame with jump-free temporal cross-fade.

        Returns True if a temporal cross-fade animation is active and needs 60fps ticking.
        """
        if not self.is_ready or not self._tex_id or width <= 0 or height <= 0:
            return False

        if snap_immediate or (not self._has_texture) or width != self._tex_w or height != self._tex_h:
            self._tex_w, self._tex_h = upload_bgra_to_gl_tex(
                self._tex_id, self._tex_w, self._tex_h, raw_bgra, width, height
            )
            self._has_texture = True
            self._has_prev_texture = False
            self._backdrop_mix = 1.0
            self._pending_frame = None
            return False

        if self._backdrop_mix < 0.999:
            # Cross-fade in flight: stage latest frame without mid-fade visual jump!
            self._pending_frame = (raw_bgra, int(width), int(height))
            return True

        # Settled at 1.0: swap settled _tex_id into _tex_prev and fade 0.0 -> 1.0 toward new frame
        self._tex_prev, self._tex_id = self._tex_id, self._tex_prev
        self._tex_prev_w, self._tex_w = self._tex_w, self._tex_prev_w
        self._tex_prev_h, self._tex_h = self._tex_h, self._tex_prev_h
        self._has_prev_texture = True

        self._tex_w, self._tex_h = upload_bgra_to_gl_tex(
            self._tex_id, self._tex_w, self._tex_h, raw_bgra, width, height
        )
        self._has_texture = True
        self._fade_start_ts = time.perf_counter()
        self._backdrop_mix = 0.0
        self._pending_frame = None
        return True

    def tick_backdrop_fade(self, now: float, gl_widget=None) -> bool:
        """Advance temporal cross-fade; returns True while still animating."""
        if self._backdrop_mix >= 0.999 and self._pending_frame is None:
            self._backdrop_mix = 1.0
            return False

        if self._backdrop_mix < 0.999:
            p = min(1.0, max(0.0, (now - self._fade_start_ts) / BACKDROP_CROSSFADE_SEC))
            self._backdrop_mix = p * p * (3.0 - 2.0 * p)
            if p < 1.0:
                return True
            self._backdrop_mix = 1.0

        if self._pending_frame is not None and gl_widget is not None:
            raw, w, h = self._pending_frame
            self._pending_frame = None
            gl_widget.makeCurrent()
            still = self.upload_backdrop_bgra(raw, w, h, snap_immediate=False)
            gl_widget.doneCurrent()
            return still

        return False

    def clear_backdrop(self) -> None:
        self._has_texture = False
        self._has_prev_texture = False
        self._backdrop_mix = 1.0
        self._pending_frame = None

    def render_capsule(
        self,
        win_phys_w: float,
        win_phys_h: float,
        capsule_phys_rect: QRectF,
        capture_phys_rect: QRectF,
        radius_phys: float,
        refraction_strength: int,
        aberration_strength: int,
        blur_px: float,
        saturation_pct: int,
        tint_opacity_pct: int,
        light_theme: bool,
        mouse_norm_x: float,
        mouse_norm_y: float,
        use_backdrop: bool,
        master_alpha: float = 1.0,
    ) -> None:
        if not self.is_ready or self._program is None or self._vbo is None or self._glf is None:
            return

        _gl.glViewport(0, 0, int(max(1, win_phys_w)), int(max(1, win_phys_h)))
        _gl.glDisable(GL_DEPTH_TEST)
        _gl.glEnable(GL_BLEND)
        _gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)

        prog = self._program
        prog.bind()

        has_bd = bool(use_backdrop and self._has_texture)
        eff_mix = float(self._backdrop_mix) if (has_bd and self._has_prev_texture) else 1.0

        self._glf.glActiveTexture(GL_TEXTURE1)
        _gl.glBindTexture(GL_TEXTURE_2D, self._tex_prev if (has_bd and self._has_prev_texture) else 0)
        self._glf.glActiveTexture(GL_TEXTURE0)
        _gl.glBindTexture(GL_TEXTURE_2D, self._tex_id if has_bd else 0)

        ul = self._ulocs
        prog.setUniformValue1i(ul["u_backdrop"], 0)
        prog.setUniformValue1i(ul["u_backdrop_prev"], 1)
        prog.setUniformValue1f(ul["u_backdrop_mix"], eff_mix)
        prog.setUniformValue1f(ul["u_master_alpha"], max(0.0, min(1.0, float(master_alpha))))
        prog.setUniformValue1i(ul["u_has_backdrop"], 1 if has_bd else 0)
        prog.setUniformValue(ul["u_win_size"], float(win_phys_w), float(win_phys_h))
        prog.setUniformValue(
            ul["u_capsule_rect"],
            float(capsule_phys_rect.x()),
            float(capsule_phys_rect.y()),
            float(capsule_phys_rect.width()),
            float(capsule_phys_rect.height()),
        )
        prog.setUniformValue(
            ul["u_capture_rect"],
            float(capture_phys_rect.x()),
            float(capture_phys_rect.y()),
            float(capture_phys_rect.width()),
            float(capture_phys_rect.height()),
        )
        prog.setUniformValue1f(ul["u_radius"], float(radius_phys))
        prog.setUniformValue1f(ul["u_refraction_px"], float(refraction_strength) * 0.72)
        prog.setUniformValue1f(ul["u_aberration"], float(aberration_strength) / 100.0)
        prog.setUniformValue1f(ul["u_blur_px"], float(blur_px))
        prog.setUniformValue1f(ul["u_saturation"], float(saturation_pct) / 100.0)
        prog.setUniformValue1f(ul["u_tint_opacity"], float(tint_opacity_pct) / 100.0)
        prog.setUniformValue1i(ul["u_light_theme"], 1 if light_theme else 0)
        prog.setUniformValue(ul["u_mouse_norm"], float(mouse_norm_x), float(mouse_norm_y))

        self._vbo.bind()
        pos_loc = prog.attributeLocation("a_pos")
        prog.enableAttributeArray(pos_loc)
        prog.setAttributeBuffer(pos_loc, GL_FLOAT, 0, 2, 0)
        _gl.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
        prog.disableAttributeArray(pos_loc)
        self._vbo.release()

        self._glf.glActiveTexture(GL_TEXTURE1)
        _gl.glBindTexture(GL_TEXTURE_2D, 0)
        self._glf.glActiveTexture(GL_TEXTURE0)
        _gl.glBindTexture(GL_TEXTURE_2D, 0)
        prog.release()

    def cleanup(self) -> None:
        for attr_name in ("_tex_id", "_tex_prev"):
            try:
                tid = getattr(self, attr_name, 0)
                if tid:
                    tex = c_uint(tid)
                    _gl.glDeleteTextures(1, byref(tex))
                    setattr(self, attr_name, 0)
            except Exception:
                pass
        try:
            if self._vbo is not None:
                self._vbo.destroy()
                self._vbo = None
        except Exception:
            pass
        self._program = None
