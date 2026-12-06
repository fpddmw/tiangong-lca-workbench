#!/usr/bin/env python3
"""Load one private env entry and inject a role-specific subset into an argv process."""
import argparse,json,os,re,stat,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
WRITE_ROLES=('editor','manager','author','flow_reviewer','batch_submitter')
READONLY_ROLES=('reviewer','auditor','arbiter_planner')
ROLES=(*WRITE_ROLES,'research','storage-read','database-read',*READONLY_ROLES)

def resolve_role_account(accounts_cfg,role):
 if not isinstance(accounts_cfg,dict):raise ValueError('Accounts config must be an object')
 if 'accounts' in accounts_cfg or 'role_bindings' in accounts_cfg:
  bindings=accounts_cfg.get('role_bindings')
  accounts=accounts_cfg.get('accounts')
  if not isinstance(bindings,dict) or not isinstance(accounts,dict):
   raise ValueError('Accounts config requires accounts and role_bindings objects')
  name=bindings.get(role)
  if name is None and role=='editor' and isinstance(accounts_cfg.get('editor'),dict):
   account=accounts_cfg['editor'];name='editor'
  else:
   if not isinstance(name,str) or not isinstance(accounts.get(name),dict):
    raise ValueError(f'Missing account binding for role {role}')
   account=accounts[name]
 else:
  name=role if role in accounts_cfg else {'author':'editor','batch_submitter':'manager'}.get(role,role)
  account=accounts_cfg.get(name)
  if not isinstance(account,dict):raise ValueError(f'Missing legacy account for role {role} ({name})')
 default={'editor':'DATA_EDITOR_SESSION_FILE','manager':'DATA_MANAGER_SESSION_FILE'}.get(name)
 return {'account_name':name,'user_id':account.get('user_id'),'session_env':account.get('session_env') or default}

def cli_state_home(root):
    root = Path(root).resolve()
    home = root / '.harness-local/cli-state'
    if home.resolve() != home:
        raise ValueError('CLI state directory must remain in the original workspace')

    cwd = Path.cwd().resolve()
    candidates = [home]
    if cwd.is_relative_to(root):
        candidates.append(cwd / '.cli-state')
    candidates.append(Path(tempfile.gettempdir()).resolve() / 'tiangong-lca-cli-state')
    for candidate in candidates:
        if candidate.resolve() != candidate:
            raise ValueError('CLI state directory must not be a symlink')
        try:
            candidate.mkdir(mode=0o700, parents=True, exist_ok=True)
            # A pre-existing directory can be read-only under the sandbox even
            # when mkdir(exist_ok=True) and ordinary permissions suggest otherwise.
            with tempfile.TemporaryFile(dir=candidate):
                pass
        except OSError:
            if candidate == candidates[-1]:
                raise
        else:
            return candidate

def read_env(path):
 info=path.lstat()
 if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:raise ValueError('Central env must be an owned regular file with 0600 permissions')
 result={}
 for n,line in enumerate(path.read_text().splitlines(),1):
  line=line.strip()
  if not line or line.startswith('#'):continue
  if line.startswith('export '):line=line[7:].lstrip()
  key,sep,value=line.partition('=')
  if not sep or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',key):raise ValueError(f'Invalid env field on line {n}')
  value=value.strip()
  if value.startswith('"'):value=json.loads(value)
  elif value.startswith("'") and value.endswith("'"):value=value[1:-1]
  result[key]=value
 return result

def cli_write_directories(root):
 # Retained task state and the current CLI's two native mutation journals.
 # CLI 0.3.1 stores these journals under HOME, independently of XDG_STATE_HOME.
 return [cli_state_home(root)/'tiangong-lca-cli',
         Path.home()/'.local/state/tiangong-lca/dataset-operations',
         Path.home()/'.local/state/tiangong-lca/review-operations']

def role_env(role,values,root=None):
 if role not in ROLES:raise ValueError(f'Unknown workbench role: {role}')
 root=Path(root) if root is not None else ROOT
 keep=('PATH','HOME','USER','LOGNAME','TMPDIR','LANG','LC_ALL','TERM','SSL_CERT_FILE','SSL_CERT_DIR')
 keep+=('HTAM_DELIVERY_ROOT','HTAM_DELIVERY_RUN_ID','HTAM_DELIVERY_REQUEST_ID','HTAM_DELIVERY_RUN_HOME',
        'HTAM_DSH_CAPACITY_ROOT','HTAM_DSH_CAPACITY_RUN_ID')
 out={k:v for k,v in os.environ.items() if k in keep}
 out['XDG_STATE_HOME']=str(cli_state_home(root))
 public=('TIANGONG_LCA_API_BASE_URL','TIANGONG_LCA_REGION','TIANGONG_LCA_SUPABASE_PUBLISHABLE_KEY','TIANGONG_LCA_OAUTH_CLIENT_ID','TIANGONG_LCA_OAUTH_REDIRECT_URI')
 for k in public:
  if k in values:out[k]=values[k]
 out['WORKBENCH_ROLE']=role
 if role in WRITE_ROLES:
  accounts,_=load_accounts_config(root)
  account=resolve_role_account(accounts,role)
  key=account['session_env']
  if not values.get(key) and role in ('author','editor') and values.get('DATA_EDITOR_SESSION_FILE'):
   key='DATA_EDITOR_SESSION_FILE'
  if not key or not values.get(key):raise ValueError(f'Missing session env {key or "binding"} for role {role}')
  if not account['user_id']:raise ValueError(f'Missing user_id for role {role}')
  out.update(TIANGONG_LCA_AUTH_MODE='oauth',TIANGONG_LCA_SESSION_FILE=values[key])
  out.update(TIANGONG_LCA_EXPECTED_PROJECT_REF=accounts['project_ref'],
             TIANGONG_LCA_EXPECTED_USER_ID=account['user_id'])
 if role in READONLY_ROLES:
  out['WORKBENCH_READONLY_ROLE']='1'
  accounts=load_accounts_config(root)[0] if accounts_config_path(root).is_file() else {}
  if accounts.get('project_ref'):out['TIANGONG_LCA_EXPECTED_PROJECT_REF']=accounts['project_ref']
  # Never fall back to an author/operator session. A review session must have
  # its own explicit binding, even when the operator chose a shared env name.
  if role in (accounts.get('role_bindings') or {}):
   account=resolve_role_account(accounts,role)
   key=account['session_env']
   if key and values.get(key):
    out.update(TIANGONG_LCA_AUTH_MODE='oauth',TIANGONG_LCA_SESSION_FILE=values[key])
    if account['user_id']:out['TIANGONG_LCA_EXPECTED_USER_ID']=account['user_id']
 if role=='research':
  for k,v in values.items():
   if k.startswith(('TIANGONG_REPORT_','TIANGONG_RESEARCH_','TIANGONG_REGION','TIANGONG_LCA_KB_SEARCH_','TIANGONG_LCA_UNSTRUCTURED_','TIANGONG_LCA_REVIEW_LLM_','DIFY_','TIANGONG_SCI_','TIANGONG_AI_','UNSTRUCTURED_')):out[k]=v
  research_aliases=(
   ('TIANGONG_LCA_UNSTRUCTURED_API_BASE_URL','UNSTRUCTURED_API_BASE_URL'),
   ('TIANGONG_LCA_UNSTRUCTURED_API_KEY','UNSTRUCTURED_AUTH_TOKEN'),
   ('TIANGONG_LCA_UNSTRUCTURED_PROVIDER','UNSTRUCTURED_PROVIDER'),
   ('TIANGONG_LCA_UNSTRUCTURED_MODEL','UNSTRUCTURED_MODEL'),
   ('TIANGONG_LCA_KB_SEARCH_API_KEY','TIANGONG_AI_APIKEY'),
   ('TIANGONG_LCA_KB_SEARCH_API_KEY','TIANGONG_SCI_APIKEY'),
   ('TIANGONG_LCA_KB_SEARCH_API_KEY','TIANGONG_REPORT_APIKEY'),
   ('TIANGONG_LCA_KB_SEARCH_API_BASE_URL','TIANGONG_RESEARCH_API_BASE_URL'),
   ('TIANGONG_LCA_KB_SEARCH_API_BASE_URL','TIANGONG_AI_SEARCH_API_BASE_URL'),
   ('TIANGONG_LCA_KB_SEARCH_API_BASE_URL','TIANGONG_AI_API_BASE_URL'),
   ('TIANGONG_LCA_KB_SEARCH_REGION','TIANGONG_REGION'),
   ('TIANGONG_LCA_REGION','TIANGONG_REGION'),
  )
  for src,dst in research_aliases:
   if values.get(src) and not out.get(dst):
    out[dst]=values[src]
 if role=='storage-read':
  for k,v in values.items():
   if k.startswith('S3_'):out[k]=v
 if role=='database-read':
  if 'CONN' not in values:raise ValueError('Database connection unavailable')
  out['CONN']=values['CONN'];out['PGOPTIONS']='-c default_transaction_read_only=on'
 # No process receives all roles, inherited tokens or unrelated service credentials.
 return out

def tool_cwd(root, explicit_cwd=None):
    root = Path(root).resolve()
    caller_cwd = Path.cwd().resolve()
    requested = explicit_cwd if explicit_cwd is not None else os.environ.get('WORKBENCH_TOOL_CWD')
    runs = (root / 'workspace/runs').resolve()
    if requested:
        raw = Path(requested)
        cwd = (raw if raw.is_absolute() else root / raw).resolve()
    elif caller_cwd.is_relative_to(runs):
        cwd = caller_cwd
    else:
        cwd = (root / 'work').resolve()
    if not cwd.is_relative_to(root):
        raise ValueError('Tool execution directory must remain in the workspace')
    try:
        cwd.mkdir(parents=True, exist_ok=True)
    except OSError:
        if requested or not caller_cwd.is_relative_to(root):
            raise
        cwd = caller_cwd
    if (cwd / '.env').exists() or (cwd / '.env').is_symlink():
        raise ValueError('Tool work directory must not contain a nested .env')
    return cwd

def runtime_config_path(root):
 root=Path(root).resolve()
 local=root/'.control/runtime.local.json'
 return local if local.is_file() else root/'.control/runtime.json'

def load_runtime_config(root):
 path=runtime_config_path(root)
 if not path.is_file():
  raise ValueError('Missing local runtime config: copy .control/runtime.template.json to .control/runtime.local.json (or .control/runtime.json)')
 data=json.loads(path.read_text(encoding='utf-8'))
 if not isinstance(data,dict):raise ValueError('Local runtime config must be an object')
 pins=Path(root)/'installation/toolchain.json'
 if pins.is_file():
  tools=json.loads(pins.read_text(encoding='utf-8'))
  for key in ('node','cli','ai_cli','foundry_runtime_cli'):
   data.setdefault(key,tools[key]['path'])
  sha=tools['foundry_manifest']['sha256']
  data.setdefault('manifest_sha256',sha)
  data.setdefault('manifest',f'.toolchain/manifests/{sha}.json')
 return data,path

def accounts_config_path(root):
 root=Path(root).resolve()
 local=root/'.control/accounts.local.json'
 return local if local.is_file() else root/'.control/accounts.json'

def load_accounts_config(root):
 path=accounts_config_path(root)
 if not path.is_file():
  raise ValueError('Missing local accounts config: copy .control/accounts.template.json to .control/accounts.local.json (or .control/accounts.json)')
 return json.loads(path.read_text(encoding='utf-8')),path

def external_material_path(root,name):
 spec,_=load_runtime_config(root)
 materials=spec.get('external_materials')
 if not isinstance(materials,dict) or not materials.get(name):
  raise ValueError(f'External material "{name}" is not configured in local runtime config (external_materials)')
 raw=Path(materials[name]).expanduser()
 return raw if raw.is_absolute() else (Path(root).resolve()/raw)

def tool_environment(root,env):
 """Expose configured commands; only the invoked command needs to be installed."""
 root=Path(root).resolve();spec,_=load_runtime_config(root)
 selected=dict(env)
 paths=[]
 if spec.get('node'):
  paths.append(str((root/spec['node']).parent))
 for key,variable in (('cli','TIANGONG_LCA_CLI_COMMAND'),('ai_cli','TIANGONG_AI_CLI_BIN')):
  if spec.get(key):selected[variable]=str(root/spec[key])
 if selected.get('HTAM_DELIVERY_ROOT')==str(root) and selected.get('HTAM_DELIVERY_RUN_ID'):
  selected['TIANGONG_LCA_CLI_COMMAND']=str(Path(__file__).with_name('native_cli_capture.py'))
 selected['PATH']=os.pathsep.join([*paths,env.get('PATH','')])
 return selected

def skill_cli_environment(root,argv,env,explicit_cwd=None):
 """Use one installed command for direct CLI calls and ordinary skill scripts."""
 root=Path(root).resolve();skills=(root/'.agents/skills').resolve()
 if argv and Path(argv[0]).name in ('tiangong-lca','tiangong-ai'):
  spec,_=load_runtime_config(root)
  key='cli' if Path(argv[0]).name=='tiangong-lca' else 'ai_cli'
  if not spec.get(key):raise ValueError(f'{key} is not configured in local runtime config')
  return [str(root/spec['node']),str(root/spec[key]),*argv[1:]],tool_environment(root,env),tool_cwd(root,explicit_cwd)
 if len(argv)<2 or argv[1].startswith('-'):
  return argv,env,root
 script=Path(argv[1]);script=(script if script.is_absolute() else root/script).resolve()
 try:relative=script.relative_to(skills)
 except ValueError:return argv,env,root
 if relative.parts[0] in ('foundry-tidas-import','foundry-tidas-authoring'):
  return argv,env,root
 if not script.is_file():return argv,env,root
 selected=tool_environment(root,env)
 interpreter=argv[0]
 if Path(interpreter).name in ('node','node.exe'):
  spec,_=load_runtime_config(root)
  interpreter=str(root/spec['node'])
 return [interpreter,str(script),*argv[2:]],selected,tool_cwd(root,explicit_cwd)

def check_public_cli_command(root, argv, role='editor'):
 """Apply the managed review boundary to direct and pinned native CLI invocations."""
 if not argv:
  return
 executable=Path(argv[0])
 if executable.name=='tiangong-lca':
  cli_args=argv[1:]
 else:
  offset=2 if executable.name in ('node','node.exe') else 1
  if len(argv)<=offset or Path(argv[offset-1]).suffix not in ('.js','.mjs'):
   return
  pinned=root/'installation/toolchain.json'
  if runtime_config_path(root).is_file():
   selected=load_runtime_config(root)[0].get('cli')
  elif pinned.is_file():
   selected=json.loads(pinned.read_text(encoding='utf-8'))['cli']['path']
  else:
   return
  if not selected or Path(argv[offset-1]).resolve()!=(root/selected).resolve():
   return
  cli_args=argv[offset:]
 from delivery_evidence import authorize_review_launcher
 from launch import enforce_role_cli_guard
 authorize_review_launcher(cli_args)
 enforce_role_cli_guard(role,cli_args)


def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('role',choices=ROLES)
 p.add_argument('--check',action='store_true')
 p.add_argument('--without-project-env',action='store_true',
                help='Run public research in an isolated directory without project credentials')
 p.add_argument('--cwd',default=None,help='Optional isolated execution directory inside workspace root')
 a,command=p.parse_known_args()
 argv=command[1:] if command and command[0]=='--' else command
 check_public_cli_command(ROOT,argv,a.role)
 if a.without_project_env:
  if a.role!='research' or a.check or not argv:
   raise ValueError('--without-project-env requires a research command')
  direct=Path(argv[0]).name=='tiangong-lca'
  argv,env,cwd=skill_cli_environment(ROOT,argv,role_env('research',{}),explicit_cwd=a.cwd)
  if cwd==ROOT:
   cwd=tool_cwd(ROOT,a.cwd)
  with tempfile.TemporaryDirectory(prefix='tiangong-local-skill-') as home:
   env['HOME']=home
   env['XDG_STATE_HOME']=str(Path(home)/'state')
   if direct:
    from delivery_evidence import execute_native
    raise SystemExit(execute_native(ROOT,argv[:2],argv[2:],env=env,cwd=cwd))
   raise SystemExit(subprocess.call(argv,env=env,cwd=cwd))
 envfile=ROOT/'.env'
 try:
  values=read_env(envfile)
 except (FileNotFoundError,PermissionError) as exc:
  if a.role=='research' and not a.check:
   raise ValueError(f'{exc}. For public research use research --without-project-env --cwd <package-directory> -- <command>.') from exc
  raise
 env=role_env(a.role,values)
 if a.check:print(json.dumps({'role':a.role,'injected_fields':sorted(set(env)-set(os.environ)),'secret_values':'never printed'}));return
 if not argv:raise ValueError('An explicit argv command is required')
 direct=bool(argv and Path(argv[0]).name=='tiangong-lca')
 argv,env,cwd=skill_cli_environment(ROOT,argv,env,explicit_cwd=a.cwd)
 if a.cwd and cwd==ROOT:
  cwd=tool_cwd(ROOT,a.cwd)
 if direct:
  from delivery_evidence import execute_native
  raise SystemExit(execute_native(ROOT,argv[:2],argv[2:],env=env,cwd=cwd))
 raise SystemExit(subprocess.call(argv,env=env,cwd=cwd))
if __name__=='__main__':
 try:main()
 except (ValueError,OSError,json.JSONDecodeError) as exc:print(json.dumps({'error':str(exc)}),file=sys.stderr);sys.exit(1)
