// L2 World Sharpen (l2ws) v2 - NVIDIA DLS with a depth-aware, distance-weighted strength, for Lineage 2
// under vkBasalt. Replaces the built-in "dls" effect in the chain.
//
// Why: the built-in DLS sharpens the whole frame with one strength, capped (0.30) by the HUD text and by
// SMAA-smoothed edges. L2 HUD windows (chat, bars, minimap, dialogs) clear depth to exactly 0 (verified
// in-game 2026-12-21), so this pass keeps the production strength (L2WS_BASE_STRENGTH == dlsSharpness)
// on the HUD, on any pixel whose 3x3 kernel reaches the HUD, on the sky and on near geometry, and ramps
// it up to L2WS_FAR_STRENGTH on distant geometry, where mips/AF blur textures the most.
// Never weaker than production anywhere. v1 (own unsharp mask clamped to the 3x3 luma range) measured
// x1.13-1.22 detail vs production DLS x1.45-1.71 on the same frame and was dropped.
// Depth is standard D3D9 Z (not reversed, not upside down): verified with DisplayDepth on 2026-12-21.
//
// Every uniform is a vkBasalt spec constant set from the config by its bare name: keep the L2WS_ prefix.
// L2WS_DEBUG = 1 shows the strength map: red = strength (0..1), blue = HUD/sky (production strength).
//
// Sharpening kernel: vkBasalt src/shader/dls.frag.glsl, licence below.
/*
  Image sharpening filter from GeForce Experience. Provided by NVIDIA Corporation.

  Copyright 2019 Suketu J. Shah. All rights reserved.
  Redistribution and use in source and binary forms, with or without modification, are permitted provided
  that the following conditions are met:
    1. Redistributions of source code must retain the above copyright notice, this list of conditions
       and the following disclaimer.
    2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions
       and the following disclaimer in the documentation and/or other materials provided with the distribution.
    3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse
       or promote products derived from this software without specific prior written permission.
  THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED
  WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A
  PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR
  ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
  LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
  INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR
  TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF
  ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
*/

uniform float L2WS_BASE_STRENGTH = 0.30;  // DLS sharpen on HUD, sky and near geometry (= dlsSharpness)
uniform float L2WS_FAR_STRENGTH  = 0.60;  // DLS sharpen at L2WS_FAR_DEPTH and beyond (0..1)
uniform float L2WS_NEAR_DEPTH    = 0.02;  // linear depth where the ramp starts (0..1, far plane 1000)
uniform float L2WS_FAR_DEPTH     = 0.25;  // linear depth where the ramp ends
uniform float L2WS_DENOISE       = 0.20;  // DLS denoise (= dlsDenoise)
uniform int   L2WS_DEBUG         = 0;     // 1 = show the strength map instead of the image

#define L2WS_HUD_DEPTH 1e-6
#define L2WS_SKY_DEPTH 0.9999
#define L2WS_FAR_PLANE 1000.0

texture L2WS_ColorTex : COLOR;
texture L2WS_DepthTex : DEPTH;
sampler L2WS_Color { Texture = L2WS_ColorTex; };
sampler L2WS_Depth { Texture = L2WS_DepthTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };

void PostProcessVS(in uint id : SV_VertexID, out float4 vpos : SV_Position, out float2 uv : TEXCOORD)
{
    uv.x = (id == 2) ? 2.0 : 0.0;
    uv.y = (id == 1) ? 2.0 : 0.0;
    vpos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
}

float luma(float3 c) { return dot(c, float3(0.299, 0.587, 0.114)); }  // JPEG Y, as dls.frag.glsl

float3 tap(float2 uv) { return tex2Dlod(L2WS_Color, float4(uv, 0.0, 0.0)).rgb; }

float sample_depth(float2 uv) { return tex2Dlod(L2WS_Depth, float4(uv, 0.0, 0.0)).x; }

float linearize(float d) { return saturate(d / (L2WS_FAR_PLANE - d * (L2WS_FAR_PLANE - 1.0))); }

float3 PS_WorldSharpen(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    const float2 px = float2(BUFFER_RCP_WIDTH, BUFFER_RCP_HEIGHT);

    // Strength: production base unless the whole 3x3 footprint is world geometry (no HUD texel), not sky.
    float dc = sample_depth(uv);
    float dmin = min(min(min(sample_depth(uv + float2(-px.x, -px.y)), sample_depth(uv + float2(0.0, -px.y))),
                         min(sample_depth(uv + float2( px.x, -px.y)), sample_depth(uv + float2(-px.x, 0.0)))),
                     min(min(sample_depth(uv + float2( px.x, 0.0)),   sample_depth(uv + float2(-px.x,  px.y))),
                         min(sample_depth(uv + float2(0.0,  px.y)),   sample_depth(uv + float2( px.x,  px.y)))));
    dmin = min(dmin, dc);
    bool world = dmin > L2WS_HUD_DEPTH && dc < L2WS_SKY_DEPTH;
    float ramp = smoothstep(L2WS_NEAR_DEPTH, L2WS_FAR_DEPTH, linearize(dc));
    float sharpen = world ? lerp(L2WS_BASE_STRENGTH, max(L2WS_FAR_STRENGTH, L2WS_BASE_STRENGTH), ramp)
                          : L2WS_BASE_STRENGTH;

    //  e  d  h
    //  a (x) b
    //  g  c  f
    float3 c = tap(uv);
    if (L2WS_DEBUG != 0)
        return world ? float3(sharpen, luma(c) * 0.5, 0.0) : float3(0.0, luma(c) * 0.25, 0.5);

    float lx = luma(c);
    float la = luma(tap(uv + float2(-px.x, 0.0)));
    float lb = luma(tap(uv + float2( px.x, 0.0)));
    float lc = luma(tap(uv + float2(0.0,  px.y)));
    float ld = luma(tap(uv + float2(0.0, -px.y)));
    float le = luma(tap(uv + float2(-px.x, -px.y)));
    float lf = luma(tap(uv + float2( px.x,  px.y)));
    float lg = luma(tap(uv + float2(-px.x,  px.y)));
    float lh = luma(tap(uv + float2( px.x, -px.y)));

    float ncmin = min(min(le, lf), min(lg, lh));
    float ncmax = max(max(le, lf), max(lg, lh));
    float npmin = min(min(min(la, lb), min(lc, ld)), lx);
    float npmax = max(max(max(la, lb), max(lc, ld)), lx);
    float lmin = 0.5 * min(ncmin, npmin) + 0.5 * npmin;   // soft local dynamic range
    float lmax = 0.5 * max(ncmax, npmax) + 0.5 * npmax;

    float lw = lmin / (lmax + 1.0 / 256.0);                                   // shadows
    float hwr = max(lmax - 0.65, 0.0) / (1.0 - 0.65);                         // highlights (halo guard)
    float hw = (1.0 - hwr * hwr) * (1.0 - hwr * hwr);
    float kernelDenoise = 1.0 / (0.001 + (-0.1 - 0.001) * L2WS_DENOISE);
    float nwr = (lmax - lmin) * kernelDenoise;                                 // noise suppression
    float boost = min(min(lw, hw), nwr * nwr);

    float k = boost * (-1.0 / 14.0 + (-1.0 / 6.5 + 1.0 / 14.0) * saturate(sharpen));
    float accum = (lx + k * (la + lb + lc + ld) + 0.5 * k * (le + lf + lg + lh)) / (1.0 + 6.0 * k);
    float delta = accum - lx;
    return saturate(c + delta);                                                // luma-only change
}

technique L2WorldSharpen
{
    pass { VertexShader = PostProcessVS; PixelShader = PS_WorldSharpen; }
}
