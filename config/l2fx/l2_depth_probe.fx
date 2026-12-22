// L2 Depth Probe (l2dp) - writes raw depth losslessly into the frame, for measurement only (never in production).
//
// Why: l2_atmos.fx needs (1 - d) at the terrain cut-off (pop-in edge), see docs/SHADER_ROADMAP.md §4. The probe
// runs ALONE in the A/B config's effects3 (Left / XF86Launch7), so its output reaches scripts/ab_capture.py
// byte-exact (vkBasalt writes ReShade passes through UNORM views), and scripts/depth_probe.py decodes it.
//
// Encoding (tests/test_depth_probe.py locks it against the decoder):
//   t = -log10(max(1 - d, 1e-8)) in [0, 8];  v = round(t / 8 * 65535);  R = v >> 8, G = v & 255
//   B = class: 0 HUD (d <= 1e-6), 85 world, 170 near-sky band (0.9999 <= d < 1, which l2ws treats as sky),
//       255 sky (d >= 1, exact clear value)
// Depth is standard D3D9 Z (not reversed), verified 2026-12-21.

#define L2DP_HUD_DEPTH 1e-6
#define L2DP_NEARSKY_DEPTH 0.9999
#define L2DP_DECADES 8.0

texture L2DP_DepthTex : DEPTH;
sampler L2DP_Depth { Texture = L2DP_DepthTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };

void PostProcessVS(in uint id : SV_VertexID, out float4 vpos : SV_Position, out float2 uv : TEXCOORD)
{
    uv.x = (id == 2) ? 2.0 : 0.0;
    uv.y = (id == 1) ? 2.0 : 0.0;
    vpos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
}

float3 PS_DepthProbe(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float d = tex2Dlod(L2DP_Depth, float4(uv, 0.0, 0.0)).x;
    if (d <= L2DP_HUD_DEPTH)
        return float3(0.0, 0.0, 0.0);
    if (d >= 1.0)
        return float3(0.0, 0.0, 1.0);

    float t = -log10(max(1.0 - d, 1e-8));
    float v = floor(saturate(t / L2DP_DECADES) * 65535.0 + 0.5);
    float hi = floor(v / 256.0);
    float lo = v - hi * 256.0;
    float cls = (d >= L2DP_NEARSKY_DEPTH) ? 170.0 : 85.0;
    return float3(hi, lo, cls) / 255.0;
}

technique L2DepthProbe
{
    pass { VertexShader = PostProcessVS; PixelShader = PS_DepthProbe; }
}
