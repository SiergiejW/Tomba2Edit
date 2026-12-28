"""What differs between the releases beyond addresses: how long each overlay is,
how many objects each area ships with, and the RAM no overlay uses.
"""

# {build: (start, end, bytes at the top for edited events)}. PAL discs load the
# resident chunk 0x2000 lower, so their window ends 0x2000 lower.
WINDOWS = {
    "us-retail": (0x8014E960, 0x80157000, 0x2000),
    "jp-retail": (0x8014FF80, 0x80157000, 0x2000),
    "eu-retail": (0x8014F600, 0x80155000, 0x1800),
    "fr-retail": (0x8014FA90, 0x80155000, 0x1800),
    "de-retail": (0x8014F7B0, 0x80155000, 0x1800),
    "it-retail": (0x8014FCC0, 0x80155000, 0x1800),
    "es-retail": (0x8014F9D0, 0x80155000, 0x1800),
    "proto-0928": (0x8014E960, 0x80157000, 0x2000),
    "proto-1111": (0x8014E960, 0x80157000, 0x2000),
}

# Records in each table object_copy._references() lists, in its order.
NATIVE_OBJECTS = (64, 29, 52, 0, 51, 30, 39, 26, 30, 8, 8, 17, 13, 28, 10, 5, 20, 3, 2, 22, 9, 0, 0, 24, 36, 39, 0, 72, 30, 21, 20, 3, 0, 10, 6, 5, 13, 13)

# How many more objects a grown table has room for. Builds not listed have the
# room for 128 in all, whatever the table held.
SPARE_OBJECTS = {name: 32 for name in ("eu-retail", "fr-retail", "de-retail", "it-retail", "es-retail")}

OVERLAY_SIZES = {
    "us-retail": {
        "A00": 285096, "A01": 202460, "A02": 201004, "A03": 78444, "A04": 250788, "A05": 234164, "A06": 284348,
        "A07": 229720, "A08": 266124, "A09": 22125, "A0A": 126520, "A0B": 115560, "A0C": 123328, "A0D": 119592,
        "A0E": 124656, "A0F": 135500, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 19068, "A0K": 93380,
        "A0L": 74832},
    "jp-retail": {
        "A00": 284700, "A01": 202000, "A02": 199552, "A03": 78524, "A04": 250252, "A05": 232864, "A06": 283300,
        "A07": 228292, "A08": 264888, "A09": 22117, "A0A": 126968, "A0B": 116012, "A0C": 123776, "A0D": 119996,
        "A0E": 125108, "A0F": 136016, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 18928, "A0K": 93172,
        "A0L": 74912},
    "eu-retail": {
        "A00": 284768, "A01": 202028, "A02": 199596, "A03": 78440, "A04": 250288, "A05": 232824, "A06": 283296,
        "A07": 228288, "A08": 265204, "A09": 22125, "A0A": 126432, "A0B": 115468, "A0C": 123240, "A0D": 119500,
        "A0E": 124568, "A0F": 135396, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 18932, "A0K": 92992,
        "A0L": 75080},
    "fr-retail": {
        "A00": 284772, "A01": 202028, "A02": 199568, "A03": 77504, "A04": 250288, "A05": 233196, "A06": 283300,
        "A07": 228280, "A08": 265216, "A09": 22125, "A0A": 126432, "A0B": 115468, "A0C": 123240, "A0D": 119504,
        "A0E": 124568, "A0F": 135396, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 18928, "A0K": 93520,
        "A0L": 75080},
    "de-retail": {
        "A00": 284792, "A01": 202040, "A02": 199608, "A03": 77504, "A04": 250288, "A05": 233180, "A06": 283304,
        "A07": 228308, "A08": 265228, "A09": 22145, "A0A": 126444, "A0B": 115484, "A0C": 123252, "A0D": 119516,
        "A0E": 124580, "A0F": 135436, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 18928, "A0K": 93520,
        "A0L": 75088},
    "it-retail": {
        "A00": 284768, "A01": 202028, "A02": 199568, "A03": 77504, "A04": 250288, "A05": 233180, "A06": 283300,
        "A07": 228288, "A08": 265212, "A09": 22125, "A0A": 126428, "A0B": 115468, "A0C": 123240, "A0D": 119504,
        "A0E": 124568, "A0F": 135396, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 18928, "A0K": 93520,
        "A0L": 75080},
    "es-retail": {
        "A00": 284768, "A01": 202024, "A02": 199576, "A03": 77504, "A04": 250284, "A05": 233196, "A06": 283300,
        "A07": 228284, "A08": 265212, "A09": 22125, "A0A": 126432, "A0B": 115468, "A0C": 123240, "A0D": 119500,
        "A0E": 124568, "A0F": 135396, "A0G": 17980, "A0H": 14016, "A0I": 15152, "A0J": 18928, "A0K": 93520,
        "A0L": 75080},
    "proto-0928": {
        "A00": 284692, "A01": 201820, "A02": 199524, "A03": 78476, "A04": 249672, "A05": 232224, "A06": 282664,
        "A07": 227452, "A08": 263532, "A09": 21917, "A0A": 126628, "A0B": 115672, "A0C": 123444, "A0D": 119696,
        "A0E": 124768, "A0F": 135736, "A0G": 17896, "A0H": 13932, "A0I": 15068, "A0J": 18840, "A0K": 93036,
        "A0L": 74480},
    "proto-1111": {
        "A00": 284692, "A01": 201820, "A02": 199556, "A03": 78476, "A04": 249696, "A05": 232048, "A06": 282864,
        "A07": 227452, "A08": 263532, "A09": 21917, "A0A": 126088, "A0B": 115132, "A0C": 122904, "A0D": 119156,
        "A0E": 124228, "A0F": 135196, "A0G": 17896, "A0H": 13932, "A0I": 15068, "A0J": 18840, "A0K": 92860,
        "A0L": 74480},
}

# Two blocks of MAIN.EXE nothing on that disc refers to, as it ships them: where
# game/new_levels.py puts its table (0x404 bytes) and its loader (0x310). JP retail
# uses the routine the others leave alone, so its loader goes further on.
SPARE_CODE = {
    "us-retail": ((0x80032AB4, "ac8cd067d44dec8bfe61c71fc968098a5e33688056d951839cb49044bee5e912"),
        (0x80079014, "e21451aebdc5bd20195731b0964c4b0e6d2c8cf3acb56baab7d0e4f793c2cd91")),
    "jp-retail": ((0x80033398, "c078a9e7219a5dd3546d019cee292f9a291ded7cccf9e0d3944357cd77330a1e"),
        (0x800847C8, "28cad1db5d2cf5cd76653f88e1fa24957011d1fb0a97ee0956c65630a0ea4d0d")),
    "eu-retail": ((0x80032B88, "a28549ae01574411d464fdafe85219106f9dc1579ae406fc0b521cb927bfa262"),
        (0x8007942C, "30cf8baca303cf9bd06e09d9c01a96fcf07014c627e2e79f69ac4a23899e1a96")),
    "fr-retail": ((0x80032FD8, "d328fe7b1c41197d315e517beb89f32cbcb0a1d76264a538a804c7cc69e2076e"),
        (0x8007987C, "490cc12e880a81e4fc983c12bb24fd6fb6ae69cea7edb94867dce6f3e1add997")),
    "de-retail": ((0x80032CDC, "4fe525c8f74439893d026d94609bc12fe48d813a805daed4f28c16896aa1d9a0"),
        (0x80079580, "226ff3eca2b663246d4337d85e91e3e32690b5868eb9f62d7fa853a34674b328")),
    "it-retail": ((0x800331F0, "aa13132a5b16acdf18801da3d7bcca93bb35ce1db65aebb868b562f12f27da4f"),
        (0x80079A94, "5922b7c8ace3385a1727793e57442964e957a7311d77dd688709125164cc9c7b")),
    "es-retail": ((0x80032FBC, "208eca075f869f2d34683790b461285df95b1abea41de097f538758f4f5ef94c"),
        (0x80079868, "566b402e26816e0de5b5485c2482a9c1f10d95199e094b9d8829cd24c74d0fa1")),
    "proto-0928": ((0x80032920, "67e202bd778f487cf6438f06c06dbfe25d949e96c16574782f5b4b48b146a3d4"),
        (0x80078E34, "7bb4fa278681fe398398962aec4cab038046f4318aacacaf38bacad023525863")),
    "proto-1111": ((0x80032AD4, "d0f52e41fc55e8f0884895c37f9a307c2e348037610ae61b1589bd7ab1f34eb1"),
        (0x80078FFC, "337329543f5b45ba59bbb162968452558f25e5e331620ce45ae138fae093f247")),
}

# What game/clone_environment.py replaces or copies, as shipped: the unused
# drawing routine its runtime goes in, the snow and the rain.
WEATHER_CODE = {
    "us-retail": ("5c1fe5e12a32cf4a6eb924a1e8d6971d4f334a64990b1a577905cd229e922cd0",
        "f258810c3af19e27a4479aea50817100b33d6f92226accae882872726d53a9aa",
        "09ac06b3b700f7749699554815d493754ec89d6b931882a850970f75435ce42d"),
    "jp-retail": ("e9bf222d5470b8f1fdfee33e58173bb1f006cfdbd5b3f4034aed74d40a2cac85",
        "217ada3bf010409cb5a165cd627b4d6d40ba5b32a512cd3f848aa49602db6916",
        "6bfcfed6c0f94c7f3c3fe938c94492b1ed991f8c5427fe25cd7b7b90864463d4"),
    "eu-retail": ("a99174638ce03df6e1e88a78ab46aa07bf3c8c9acc7dd1f5f80c3a4039c0f1a3",
        "50fe56bf4c018cedf57e23ae0bee2380b429a96b7caf43877d0465fe8f496b05",
        "bd33066d92fd511a8a1ab6d2a737dab1791e627b68d04945c4e540118fba245c"),
    "fr-retail": ("4cdd79fd7d6dd70d364d36b424a795bc803be5ee889fc3f04c150fe95e1c92b1",
        "0f9e3a8849ee843259eb7348fe5ee2a00635a299c13d74c090ab8c8bb1ba2445",
        "7ea3805b021da113c6e4f642794a0b196c2af49b15e08cfed118090d04d6e233"),
    "de-retail": ("ba4aff3ae7740d680893c366165c11f175cba4e76cae714cb6eb04128c433755",
        "1e3715c53b6900e233f5fdb91fa6c3d208258157669c451271a472ed78561c99",
        "5880592997e7a2124f75c2b1a044ced79074a35f6e240fe91920e77da6ce1ff4"),
    "it-retail": ("76bc2b488433a00a2ea2b67b6591d27c1120df1e946b59b3a91de390e0006a2d",
        "701d19a7b8f42bffb9c08b6e0f6da6ac70b4542931bd3f16c0c14e8b94edb47a",
        "df14b4f0500c246581addad1058d283323299b2d814ed8429cac93c711c648d1"),
    "es-retail": ("8e8a7664fcb0829097c3cfab63d32425993ea7a64457835df6784af5d23b60d6",
        "d9267268a5ab3fe239240972f8f4e9629cadfd8559b1e034e8b0d6e33c8465d9",
        "9caf42a3d4f99d7002a885057d357c00b0ea0f8e35b1849872ea4c99210cce02"),
    "proto-0928": ("178a325bbc2265155f4f61b2c5f99a1bb9d61a65b455ec250423583d7cbb043a",
        "4cafc60803e7bc59b34be9a19cc5b07b907ddd7811e4657c6bcdf5b9ff67579f",
        "d3584affec58ddd017abb939eecc894c0cc25fe9e969f55c0ac7825bd08316a4"),
    "proto-1111": ("436d4184a1758b0f027ee5cc60281a235a60a8692f96863caa75d48999e4e67d",
        "b37d177c1bd02c2f7be5add5b3ab38ac7acfec8bad861d376c79d322510679c2",
        "bea5b2961b3a766c861ea6172b80e34be16873b235039f2c53041f6cf98a5cb4"),
}

# What the four library routines game/slide.py writes over hold, as shipped.
SLIDE_CODE = {
    "us-retail": "6e2e81636223a8f1848b7461f31133ab2904dc50fe10f12e5283c2620172d1e3",
    "jp-retail": "0234c992017e93cd69caef720bf15b7055ac1e3c2a6a32cdbaa70b92cde1241e",
    "eu-retail": "2b362a3df168490a86bfeeda60f85ed7c80263538a9251f1e567c145f7dc451f",
    "fr-retail": "a6cb2dbe9b87f789d4d3f65fdb02098a8931f0240bc168d81208b1fbe249c9c7",
    "de-retail": "f436796e5f7efd44675d5a36f1f5671894b6735152c07a01719848427f7d9b7b",
    "it-retail": "e7ba0197b082084da5d51a67b9b86fc426a743439ca4d18714b76e728d6f19e7",
    "es-retail": "54fe56e30e6ad6557a7c35bbb8bea9d04015d5aba9ee2a8ad1219df5ff5d5539",
    "proto-0928": "220f081ec272ba1138574b758605ca4289f4d4ce5be009915141b38308309bb5",
    "proto-1111": "310c5d97ec24062d6c05b2198315547b210ddee6232f3a0922bbf7213c564005",
}
