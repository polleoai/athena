import safe_write  # Security Rule 2: nothing is written outside the vault
import sys, os, json

# model_runner comes from the code root, never from argv[1] (the vault: data only,
# and a session in it could plant bin/lib/model_runner.py). kb's run_body has put
# the code root's bin/lib on sys.path; run as a file (tests), it is this file's dir.
if '__file__' in globals():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model_runner  # noqa: E402  (#254: the loopback check the runner uses)
import profile_pin  # noqa: E402  (#260: a launcher's pin on the profile)

REPLACED = (
    "  The openai, gemini and ollama options and --key are no longer supported (#254):\n"
    "  they stored a provider and a plain-text key that nothing used.\n"
    "  To run page processing on a local model instead of the claude CLI:\n"
    "    kb config set llm local --base-url http://127.0.0.1:PORT/v1 --model NAME\n"
    "  To go back to the claude CLI (the default):\n"
    "    kb config set llm claude"
)
LEFTOVER_KEY = (
    "  [llm] has a stored api_key that Athena never used (#254). Delete it with:\n"
    "    kb config unset llm"
)

def _flag(name):
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
    return None

kb_root = sys.argv[1]
args = sys.argv[2:]
config_path = os.path.join(kb_root, '.athena', 'config.json')

def load_config():
    if os.path.exists(config_path):
        try:
            with open(config_path) as f:
                cfg = json.load(f)
        except (json.JSONDecodeError, IOError, UnicodeDecodeError):
            cfg = None
        if not isinstance(cfg, dict):
            # Never rewrite a config we can't read: a fresh {} would drop the
            # vault's profile (an untrusted-content vault would lose it) (#254).
            print(f"Refused: {config_path} is not a readable JSON object. Fix or remove it by hand first.")
            sys.exit(1)
        return cfg
    return {}

def save_config(cfg):
    safe_write.makedirs(kb_root, os.path.dirname(config_path))
    with safe_write.open_in(kb_root, config_path, 'w') as f:
        json.dump(cfg, f, indent=2)
    print(f"Config saved: {config_path}")

if not args or args[0] == 'show':
    cfg = load_config()
    _pinned, _problem = profile_pin.pin()
    if _pinned:
        print(f"Profile: {_pinned} (pinned by this vault's launcher; config.json can't change it)")
        if _problem:
            print(f"  {_problem}")
    if not cfg:
        print("No configuration set.")
        print("  kb config set llm local --base-url http://127.0.0.1:PORT/v1 --model NAME  # a local model")
        print("  kb config set llm claude        # the claude CLI (the default)")
    else:
        print("Athena Configuration:")
        for section, values in cfg.items():
            print(f"  [{section}]")
            if isinstance(values, dict):
                for k, v in values.items():
                    if k == 'api_key':
                        continue  # never printed, not even in part
                    print(f"    {k}: {v}")
                if section == 'llm' and 'api_key' in values:
                    print(LEFTOVER_KEY)
            else:
                print(f"    {values}")

elif args[0] in ('set', 'unset') and len(args) >= 2 and args[1] == 'profile':
    print("The vault profile can't be set, changed or removed with kb config.")
    print("  It is fixed when the vault is created (an untrusted-content vault stays one).")
    sys.exit(1)

elif args[0] == 'set' and len(args) >= 3:
    section = args[1]
    value = args[2]
    cfg = load_config()

    if section == 'llm':
        if '--key' in args or value not in ('local', 'claude'):
            print(f"Unknown or removed LLM option: {value}" + (" --key" if '--key' in args else ""))
            print(REPLACED)
            sys.exit(1)
        if value == 'claude':
            if cfg.get('profile') == model_runner.UNTRUSTED_CONTENT or profile_pin.pin()[0]:
                print("This vault's profile (untrusted-content) doesn't allow the claude CLI to read captured text.")
                print("  Keep the local backend: kb config set llm local --base-url ... --model ...")
                sys.exit(1)
            llm_cfg = {'backend': 'claude-cli'}
        else:
            base_url, model = _flag('--base-url'), _flag('--model')
            if not base_url or not model:
                print("kb config set llm local needs both --base-url and --model:")
                print("  kb config set llm local --base-url http://127.0.0.1:PORT/v1 --model NAME")
                sys.exit(1)
            check = model_runner.loopback_url(base_url)
            if not check['ok']:
                print(f"Refused: {check['reason']}")
                sys.exit(1)
            llm_cfg = {'backend': 'local', 'base_url': base_url, 'model': model}
        cfg['llm'] = llm_cfg
        save_config(cfg)
        print("Page processing: " + ("the claude CLI" if value == 'claude' else f"local model {model} at {base_url}"))
    else:
        cfg.setdefault(section, {})[value] = args[3] if len(args) > 3 else True
        save_config(cfg)

elif args[0] == 'unset' and len(args) >= 2:
    cfg = load_config()
    section = args[1]
    if section in cfg:
        del cfg[section]
        save_config(cfg)
        print(f"Removed: {section}")
    else:
        print(f"Not set: {section}")

else:
    print("Usage:")
    print("  kb config                         # show current config")
    print("  kb config set llm local --base-url http://127.0.0.1:PORT/v1 --model NAME")
    print("                                    # run page processing on a local model")
    print("  kb config set llm claude          # the claude CLI (the default)")
    print("  kb config unset llm               # remove LLM config")