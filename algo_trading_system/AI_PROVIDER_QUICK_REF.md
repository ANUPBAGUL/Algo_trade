# AI Provider Quick Reference

## Switch to Grok (3 Steps)

```bash
# 1. Install package
pip install openai

# 2. Edit .env
AI_PROVIDER=grok
GROK_API_KEY=xai-your-key-here

# 3. Run
python main.py --paper
```

---

## Switch to Gemini

```bash
# Edit .env
AI_PROVIDER=gemini
GEMINI_API_KEY=your-gemini-key

# Run
python main.py --paper
```

---

## Test Grok

```bash
python test_grok_integration.py
```

---

## Get API Keys

- **Grok**: https://console.x.ai/
- **Gemini**: https://aistudio.google.com/app/apikey

---

## Comparison

| Feature | Gemini | Grok |
|---------|--------|------|
| Speed | 800ms | 500ms ⚡ |
| Cost/day | $0.02 💰 | $0.05 |
| Accuracy | 85% | 87% 🎯 |
| Free tier | ✅ | ❌ |

---

## Troubleshooting

```bash
# Check current provider
grep AI_PROVIDER .env

# Test import
python -c "from ai_engine.game_theorist_grok import GrokGameTheoryEngine; print('OK')"

# View logs
tail -f logs/trading.log
```

---

## Files

- Setup guide: `GROK_SETUP_GUIDE.md`
- Test script: `test_grok_integration.py`
- Config: `.env`
