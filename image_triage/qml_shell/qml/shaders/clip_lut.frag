#version 440
// A clip's look on its video as it plays (VideoStage.qml): every pixel through the look's color table (clip_lut.py), trilinear.
// The table is N*N by N: the color (r, g, b) is at x = b*N + r, y = g. Rebuild clip_lut.frag.qsb after a change:
//   qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o clip_lut.frag.qsb clip_lut.frag   (qsb comes with PySide6)
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float size;          // N
};
layout(binding = 1) uniform sampler2D source;
layout(binding = 2) uniform sampler2D table;

vec3 slice(float b, vec3 c) {
    vec2 at = vec2((b * size + c.r * (size - 1.0) + 0.5) / (size * size), (c.g * (size - 1.0) + 0.5) / size);
    return texture(table, at).rgb;
}

void main() {
    vec4 p = texture(source, qt_TexCoord0);
    vec3 c = p.a > 0.0 ? clamp(p.rgb / p.a, 0.0, 1.0) : vec3(0.0);
    float b = c.b * (size - 1.0);
    float b0 = floor(b);
    float b1 = min(b0 + 1.0, size - 1.0);
    vec3 o = mix(slice(b0, c), slice(b1, c), b - b0);
    fragColor = vec4(o * p.a, p.a) * qt_Opacity;
}
