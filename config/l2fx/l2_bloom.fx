// L2 Bloom (l2bloom) - glare around real light sources for Lineage 2 under vkBasalt, HUD-masked by depth.
//
// Why (docs/SHADER_ROADMAP.md §5, §6.2): after the colour grade, the next large-area, low-frequency cue is glare.
// In an LDR MMO a naive bloom washes the frame and halos the UI; every rule below comes from an offline preview
// on real captures (scripts/bloom_model.py, tests/test_bloom.py keep both in sync):
//   * Pseudo-HDR luma (per-channel inverse Reinhard, input capped at L2B_MAX_IN) gives the ENERGY; the visible
//     linear colour gives the HUE (per-channel pseudo-HDR turned warm-white halos orange).
//   * Emission is decided on 4x4 block means: nameplates, shop signs and on-screen messages write depth (the HUD
//     mask misses them) but their 1-2 px strokes average out with the dark background; lights >= 4 px glow.
//   * Threshold near clipping (pseudo-HDR 6 ~ sRGB 240), RELATIVE to the 32x18 neighbourhood mean (big bright
//     areas stop emitting inside), and neutral sources emit only L2B_NEUTRAL: clipped skin, white hair and cloth
//     share the luma of a flame core; in L2 light sources (fire, lanterns, magic, festive lights) are coloured.
//   * Sky (depth == 1) emits L2B_SKY of it (a sunset sky veiled the whole frame); HUD (depth == 0) neither emits
//     nor receives (bit-exact).
//   * Pyramid 1/4 -> 1/128 (13-tap down, 9-tap tent additive up), composite in pseudo-HDR with forward Reinhard:
//     brightening rolls off toward white, never clips.
// Chain position: after SMAA, before deband and the LUT (the grade sees the glow like any other light).
// L2B_DEBUG = 1: the glow alone (HUD dark blue).

uniform float L2B_THRESHOLD = 6.0;   // pseudo-HDR luma where emission starts (linear 0.86, sRGB ~240)
uniform float L2B_KNEE      = 0.25;  // soft knee half-width, fraction of the threshold (starts at sRGB ~234)
uniform float L2B_RELATIVE  = 1.5;   // threshold >= RELATIVE x pseudo-HDR mean of the neighbourhood
uniform float L2B_INTENSITY = 0.3;   // fraction of the emitted energy added back (spread over the levels)
uniform float L2B_NEUTRAL   = 0.2;   // neutral (white/grey) sources emit this fraction: surfaces, not lights
uniform float L2B_SKY       = 0.15;  // sky emits this fraction: not a light source
uniform int   L2B_DEBUG     = 0;

#define L2B_HUD_DEPTH 1e-6
#define L2B_MAX_IN 0.97
#define L2B_LEVELS 6
#define L2B_CHROMA_LO 0.50
#define L2B_CHROMA_HI 0.80
#define L2B_GAMMA 2.2
#define L2B_LUMA float3(0.2126, 0.7152, 0.0722)

texture L2B_ColorTex : COLOR;
texture L2B_DepthTex : DEPTH;
texture L2B_GridTex { Width = 32; Height = 18; Format = RGBA16F; };
texture L2B_Down0Tex { Width = BUFFER_WIDTH / 4; Height = BUFFER_HEIGHT / 4; Format = RGBA16F; };
texture L2B_Down1Tex { Width = BUFFER_WIDTH / 8; Height = BUFFER_HEIGHT / 8; Format = RGBA16F; };
texture L2B_Down2Tex { Width = BUFFER_WIDTH / 16; Height = BUFFER_HEIGHT / 16; Format = RGBA16F; };
texture L2B_Down3Tex { Width = BUFFER_WIDTH / 32; Height = BUFFER_HEIGHT / 32; Format = RGBA16F; };
texture L2B_Down4Tex { Width = BUFFER_WIDTH / 64; Height = BUFFER_HEIGHT / 64; Format = RGBA16F; };
texture L2B_Down5Tex { Width = BUFFER_WIDTH / 128; Height = BUFFER_HEIGHT / 128; Format = RGBA16F; };
texture L2B_Up0Tex { Width = BUFFER_WIDTH / 4; Height = BUFFER_HEIGHT / 4; Format = RGBA16F; };
texture L2B_Up1Tex { Width = BUFFER_WIDTH / 8; Height = BUFFER_HEIGHT / 8; Format = RGBA16F; };
texture L2B_Up2Tex { Width = BUFFER_WIDTH / 16; Height = BUFFER_HEIGHT / 16; Format = RGBA16F; };
texture L2B_Up3Tex { Width = BUFFER_WIDTH / 32; Height = BUFFER_HEIGHT / 32; Format = RGBA16F; };
texture L2B_Up4Tex { Width = BUFFER_WIDTH / 64; Height = BUFFER_HEIGHT / 64; Format = RGBA16F; };

sampler L2B_Color { Texture = L2B_ColorTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2B_Depth { Texture = L2B_DepthTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2B_Grid  { Texture = L2B_GridTex; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = POINT; };
#define L2B_SAMPLER(name) sampler L2B_##name { Texture = L2B_##name##Tex; MinFilter = LINEAR; MagFilter = LINEAR; \
                                               MipFilter = POINT; AddressU = CLAMP; AddressV = CLAMP; };
L2B_SAMPLER(Down0)
L2B_SAMPLER(Down1)
L2B_SAMPLER(Down2)
L2B_SAMPLER(Down3)
L2B_SAMPLER(Down4)
L2B_SAMPLER(Down5)
L2B_SAMPLER(Up0)
L2B_SAMPLER(Up1)
L2B_SAMPLER(Up2)
L2B_SAMPLER(Up3)
L2B_SAMPLER(Up4)

void PostProcessVS(in uint id : SV_VertexID, out float4 vpos : SV_Position, out float2 uv : TEXCOORD)
{
    uv.x = (id == 2) ? 2.0 : 0.0;
    uv.y = (id == 1) ? 2.0 : 0.0;
    vpos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
}

static const float2 L2B_PX = float2(1.0 / BUFFER_WIDTH, 1.0 / BUFFER_HEIGHT);

float  sample_depth(float2 uv) { return tex2Dlod(L2B_Depth, float4(uv, 0.0, 0.0)).x; }
float3 to_lin(float3 c)        { return pow(max(c, 0.0), L2B_GAMMA); }
float3 inv_reinhard(float3 c)  { float3 m = clamp(c, 0.0, L2B_MAX_IN); return m / (1.0 - m); }
float  inv_reinhard1(float c)  { float m = clamp(c, 0.0, L2B_MAX_IN); return m / (1.0 - m); }

// Pseudo-HDR energy a linear colour emits, given the neighbourhood's mean linear luma (== bloom_model.emission).
float3 emission(float3 lin, float lavg)
{
    float lh = dot(inv_reinhard(lin), L2B_LUMA);
    float ll = dot(lin, L2B_LUMA);
    float thr = max(L2B_THRESHOLD, L2B_RELATIVE * inv_reinhard1(lavg));
    float k = L2B_KNEE * thr;
    float soft = clamp(lh - thr + k, 0.0, 2.0 * k);
    soft = soft * soft / (4.0 * k + 1e-5);
    float excess = max(soft, lh - thr);
    if (excess <= 0.0 || ll <= 0.0)
        return 0.0;
    float mx = max(lin.r, max(lin.g, lin.b));
    float chroma = mx > 0.0 ? 1.0 - min(lin.r, min(lin.g, lin.b)) / mx : 0.0;
    float t = saturate((chroma - L2B_CHROMA_LO) / (L2B_CHROMA_HI - L2B_CHROMA_LO));
    excess *= L2B_NEUTRAL + (1.0 - L2B_NEUTRAL) * t * t * (3.0 - 2.0 * t);
    return lin * (excess / ll);
}

// Pass 1: per 32x18 cell, mean linear luma of the non-HUD pixels (8x8 taps).
float4 PS_Grid(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float2 cell = floor(pos.xy);
    float s = 0.0, n = 0.0;
    [loop] for (int j = 0; j < 8; j++)
    {
        [loop] for (int i = 0; i < 8; i++)
        {
            float2 tuv = (cell + (float2(i, j) + 0.5) / 8.0) / float2(32.0, 18.0);
            if (sample_depth(tuv) > L2B_HUD_DEPTH)
            {
                s += dot(to_lin(tex2Dlod(L2B_Color, float4(tuv, 0.0, 0.0)).rgb), L2B_LUMA);
                n += 1.0;
            }
        }
    }
    return float4(n > 0.0 ? s / n : 0.0, 0.0, 0.0, 1.0);
}

// Pass 2 (1/4 res): emission of each 4x4 block mean; HUD counts as black, sky weighs L2B_SKY.
float4 PS_Emit(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float2 base = floor(pos.xy) * 4.0;
    float3 acc = 0.0;
    float wsum = 0.0;
    [unroll] for (int j = 0; j < 4; j++)
    {
        [unroll] for (int i = 0; i < 4; i++)
        {
            float2 tuv = (base + float2(i, j) + 0.5) * L2B_PX;
            float d = sample_depth(tuv);
            if (d > L2B_HUD_DEPTH)
            {
                acc += to_lin(tex2Dlod(L2B_Color, float4(tuv, 0.0, 0.0)).rgb);
                wsum += d >= 1.0 ? L2B_SKY : 1.0;
            }
        }
    }
    if (wsum <= 0.0)
        return 0.0;
    float lavg = tex2Dlod(L2B_Grid, float4((base + 2.0) * L2B_PX, 0.0, 0.0)).x;
    return float4(emission(acc / 16.0, lavg) * (wsum / 16.0), 1.0);
}

// 13-tap downsample (Jimenez 2014): 4x4 source footprint, weights sum to 1 (energy-preserving, no aliasing).
float3 down13(sampler s, float2 uv, float2 texel)
{
    float3 a = tex2Dlod(s, float4(uv + texel * float2(-2.0, -2.0), 0.0, 0.0)).rgb;
    float3 b = tex2Dlod(s, float4(uv + texel * float2( 0.0, -2.0), 0.0, 0.0)).rgb;
    float3 c = tex2Dlod(s, float4(uv + texel * float2( 2.0, -2.0), 0.0, 0.0)).rgb;
    float3 d = tex2Dlod(s, float4(uv + texel * float2(-2.0,  0.0), 0.0, 0.0)).rgb;
    float3 e = tex2Dlod(s, float4(uv, 0.0, 0.0)).rgb;
    float3 f = tex2Dlod(s, float4(uv + texel * float2( 2.0,  0.0), 0.0, 0.0)).rgb;
    float3 g = tex2Dlod(s, float4(uv + texel * float2(-2.0,  2.0), 0.0, 0.0)).rgb;
    float3 h = tex2Dlod(s, float4(uv + texel * float2( 0.0,  2.0), 0.0, 0.0)).rgb;
    float3 i = tex2Dlod(s, float4(uv + texel * float2( 2.0,  2.0), 0.0, 0.0)).rgb;
    float3 j = tex2Dlod(s, float4(uv + texel * float2(-1.0, -1.0), 0.0, 0.0)).rgb;
    float3 k = tex2Dlod(s, float4(uv + texel * float2( 1.0, -1.0), 0.0, 0.0)).rgb;
    float3 l = tex2Dlod(s, float4(uv + texel * float2(-1.0,  1.0), 0.0, 0.0)).rgb;
    float3 m = tex2Dlod(s, float4(uv + texel * float2( 1.0,  1.0), 0.0, 0.0)).rgb;
    return e * 0.125 + (a + c + g + i) * 0.03125 + (b + d + f + h) * 0.0625 + (j + k + l + m) * 0.125;
}

// 9-tap tent upsample of a lower level (texel = that level's texel size).
float3 tent9(sampler s, float2 uv, float2 texel)
{
    float3 r = tex2Dlod(s, float4(uv, 0.0, 0.0)).rgb * 4.0;
    r += (tex2Dlod(s, float4(uv + texel * float2(-1.0, 0.0), 0.0, 0.0)).rgb +
          tex2Dlod(s, float4(uv + texel * float2( 1.0, 0.0), 0.0, 0.0)).rgb +
          tex2Dlod(s, float4(uv + texel * float2(0.0, -1.0), 0.0, 0.0)).rgb +
          tex2Dlod(s, float4(uv + texel * float2(0.0,  1.0), 0.0, 0.0)).rgb) * 2.0;
    r += tex2Dlod(s, float4(uv + texel * float2(-1.0, -1.0), 0.0, 0.0)).rgb +
         tex2Dlod(s, float4(uv + texel * float2( 1.0, -1.0), 0.0, 0.0)).rgb +
         tex2Dlod(s, float4(uv + texel * float2(-1.0,  1.0), 0.0, 0.0)).rgb +
         tex2Dlod(s, float4(uv + texel * float2( 1.0,  1.0), 0.0, 0.0)).rgb;
    return r / 16.0;
}

// Texel of the level BUFFER / div as the texture is really allocated (integer division: at 1008 px high 1/128 is
// 7 texels, not 7.875), so the 13-tap / tent footprints stay exactly 1 texel apart on every level and axis.
#define L2B_TEXEL(div) (1.0 / float2(int(BUFFER_WIDTH / (div)), int(BUFFER_HEIGHT / (div))))
float4 PS_Down1(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target { return float4(down13(L2B_Down0, uv, L2B_TEXEL(4)), 1.0); }
float4 PS_Down2(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target { return float4(down13(L2B_Down1, uv, L2B_TEXEL(8)), 1.0); }
float4 PS_Down3(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target { return float4(down13(L2B_Down2, uv, L2B_TEXEL(16)), 1.0); }
float4 PS_Down4(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target { return float4(down13(L2B_Down3, uv, L2B_TEXEL(32)), 1.0); }
float4 PS_Down5(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target { return float4(down13(L2B_Down4, uv, L2B_TEXEL(64)), 1.0); }

float4 PS_Up4(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target
{ return float4(tent9(L2B_Down5, uv, L2B_TEXEL(128)) + tex2Dlod(L2B_Down4, float4(uv, 0.0, 0.0)).rgb, 1.0); }
float4 PS_Up3(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target
{ return float4(tent9(L2B_Up4, uv, L2B_TEXEL(64)) + tex2Dlod(L2B_Down3, float4(uv, 0.0, 0.0)).rgb, 1.0); }
float4 PS_Up2(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target
{ return float4(tent9(L2B_Up3, uv, L2B_TEXEL(32)) + tex2Dlod(L2B_Down2, float4(uv, 0.0, 0.0)).rgb, 1.0); }
float4 PS_Up1(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target
{ return float4(tent9(L2B_Up2, uv, L2B_TEXEL(16)) + tex2Dlod(L2B_Down1, float4(uv, 0.0, 0.0)).rgb, 1.0); }
float4 PS_Up0(float4 p : SV_Position, float2 uv : TEXCOORD) : SV_Target
{ return float4(tent9(L2B_Up1, uv, L2B_TEXEL(8)) + tex2Dlod(L2B_Down0, float4(uv, 0.0, 0.0)).rgb, 1.0); }

// Composite: pseudo-HDR add + forward Reinhard per channel; HUD and pixels without glow are returned untouched.
float3 PS_Bloom(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float3 col = tex2Dlod(L2B_Color, float4(uv, 0.0, 0.0)).rgb;
    float d = sample_depth(uv);
    float3 b = tent9(L2B_Up0, uv, L2B_TEXEL(4)) * (L2B_INTENSITY / L2B_LEVELS);
    if (L2B_DEBUG == 1)
        return d <= L2B_HUD_DEPTH ? float3(0.0, 0.0, 0.25) : pow(b / (1.0 + b), 1.0 / L2B_GAMMA);
    if (d <= L2B_HUD_DEPTH || max(b.r, max(b.g, b.b)) <= 0.0)
        return col;
    float3 l = to_lin(col);
    float3 h = inv_reinhard(l);
    float3 ol = l + (h + b) / (1.0 + h + b) - h / (1.0 + h);
    float3 res = pow(saturate(ol), 1.0 / L2B_GAMMA);
    return b > 0.0 ? res : col;
}

technique L2Bloom
{
    pass { VertexShader = PostProcessVS; PixelShader = PS_Grid;  RenderTarget = L2B_GridTex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Emit;  RenderTarget = L2B_Down0Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down1; RenderTarget = L2B_Down1Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down2; RenderTarget = L2B_Down2Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down3; RenderTarget = L2B_Down3Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down4; RenderTarget = L2B_Down4Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down5; RenderTarget = L2B_Down5Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Up4;   RenderTarget = L2B_Up4Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Up3;   RenderTarget = L2B_Up3Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Up2;   RenderTarget = L2B_Up2Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Up1;   RenderTarget = L2B_Up1Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Up0;   RenderTarget = L2B_Up0Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Bloom; }
}
