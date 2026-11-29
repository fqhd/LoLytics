from model.dataset import vectorize_state

def test_vectorize_state():
    state = {
        'champions': ['Annie', 'Riven', 'Aatrox', 'Leona', 'Jinx', 'Aphelios', 'Zaahen', 'Khazix', 'Ahri', 'Anivia'],
        'teams': [
            {
                'players': [
                    {
                        'kill_gold': 740,
                        'kills': 8,
                        'deaths': 3,
                        'assists': 4,
                        'baron_timer': 84924,
                        'elder_timer': 4982,
                        'death_timer': 0,
                        'level': 5
                    },
                    {
                        'kill_gold': 545,
                        'kills': 9,
                        'deaths': 14,
                        'assists': 20,
                        'baron_timer': 47194,
                        'elder_timer': 1649,
                        'death_timer': 5000,
                        'level': 8
                    },
                    {
                        'kill_gold': 12159,
                        'kills': 6,
                        'deaths': 5,
                        'assists': 31,
                        'baron_timer': 4658,
                        'elder_timer': 71654,
                        'death_timer': 0,
                        'level': 17
                    },
                    {
                        'kill_gold': 56598,
                        'kills': 12,
                        'deaths': 8,
                        'assists': 9,
                        'baron_timer': 13265,
                        'elder_timer': 84569,
                        'death_timer': 12000,
                        'level': 11
                    },
                    {
                        'kill_gold': 58,
                        'kills': 1,
                        'deaths': 13,
                        'assists': 2,
                        'baron_timer': 0,
                        'elder_timer': 0,
                        'death_timer': 3000,
                        'level': 9
                    }
                ],
                'drakes': ['HEXTECH_DRAGON', 'FIRE_DRAGON'],
                'rifts': 0,
                'grubs': 2,
                'towers': [1, 1, 1, 1, 1, 1, 1, 1, 1, 492, 48958],
                'inhibs': [0, 3274, 23983]
            },
            {
                'players': [
                    {
                        'kill_gold': 643,
                        'kills': 4,
                        'deaths': 13,
                        'assists': 49,
                        'baron_timer': 12145,
                        'elder_timer': 98564,
                        'death_timer': 8000,
                        'level': 16
                    },
                    {
                        'kill_gold': 95684,
                        'kills': 56,
                        'deaths': 15,
                        'assists': 12,
                        'baron_timer': 32569,
                        'elder_timer': 12345,
                        'death_timer': 0,
                        'level': 9
                    },
                    {
                        'kill_gold': 85695,
                        'kills': 52,
                        'deaths': 7,
                        'assists': 32,
                        'baron_timer': 65983,
                        'elder_timer': 4856,
                        'death_timer': 15000,
                        'level': 15
                    },
                    {
                        'kill_gold': 21639,
                        'kills': 10,
                        'deaths': 1,
                        'assists': 0,
                        'baron_timer': 256983,
                        'elder_timer': 14582,
                        'death_timer': 0,
                        'level': 13
                    },
                    {
                        'kill_gold': 5,
                        'kills': 12,
                        'deaths': 32,
                        'assists': 8,
                        'baron_timer': 56,
                        'elder_timer': 56,
                        'death_timer': 25000,
                        'level': 19
                    }
                ],
                'drakes': ['EARTH_DRAGON'],
                'rifts': 1,
                'grubs': 0,
                'towers': [1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 125],
                'inhibs': [0, 0, 0]
            }
        ],
        'win': True,
        'time': 100
    }

    pred = vectorize_state(state)
    truth = [
        # Team 1 – players (5 × 8 = 40)
        740, 8, 3, 4, 84924, 4982, 0, 5,
        545, 9, 14, 20, 47194, 1649, 5000, 8,
        12159, 6, 5, 31, 4658, 71654, 0, 17,
        56598, 12, 8, 9, 13265, 84569, 12000, 11,
        58, 1, 13, 2, 0, 0, 3000, 9,
        # Team 1 – drakes (24) + rifts + grubs (2)
        0, 0, 0, 1, 0, 0,          # HEXTECH_DRAGON (idx 3)
        0, 0, 0, 0, 1, 0,          # FIRE_DRAGON   (idx 4)
        0, 0, 0, 0, 0, 0,          # empty
        0, 0, 0, 0, 0, 0,          # empty
        0, 2,                       # rifts, grubs
        # Team 1 – towers (11) + inhibs (3)
        1, 1, 1, 1, 1, 1, 1, 1, 1, 492, 48958,
        0, 3274, 23983,
        # Team 2 – players (5 × 8 = 40)
        643, 4, 13, 49, 12145, 98564, 8000, 16,
        95684, 56, 15, 12, 32569, 12345, 0, 9,
        85695, 52, 7, 32, 65983, 4856, 15000, 15,
        21639, 10, 1, 0, 256983, 14582, 0, 13,
        5, 12, 32, 8, 56, 56, 25000, 19,
        # Team 2 – drakes (24) + rifts + grubs (2)
        1, 0, 0, 0, 0, 0,          # EARTH_DRAGON (idx 0)
        0, 0, 0, 0, 0, 0,          # empty
        0, 0, 0, 0, 0, 0,          # empty
        0, 0, 0, 0, 0, 0,          # empty
        1, 0,                       # rifts, grubs
        # Team 2 – towers (11) + inhibs (3)
        1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 125,
        0, 0, 0,
        # time
        100,
    ]

    assert len(pred) == 161
    assert len(pred) == len(truth)
    for i in range(len(pred)):
        assert pred[i] == truth[i], f"mismatch at index {i}: pred={pred[i]} truth={truth[i]}"
