'use strict';
// Claude Code role subagents. One source renders every owned definition.
const path=require('node:path');

// The catalog is the only source of Claude model IDs. A new version or family is a catalog edit.
const CATALOG=JSON.parse(require('node:fs').readFileSync(path.join(__dirname,'..','..','config','claude-models.json'),'utf8'));
function defaults(catalog){
 const model=catalog?.default?.model,effort=catalog?.default?.effort;
 const entry=Array.isArray(catalog?.models)?catalog.models.find(item=>item?.id===model):undefined;
 if(catalog?.schema!==1||!entry||!Array.isArray(catalog.efforts)||!catalog.efforts.includes(effort))
  throw Error('Unknown Claude role model in config/claude-models.json: '+JSON.stringify({model,effort}));
 // Planner, final-reviewer and arbiter run on the default, so the default must serve protected roles.
 if(entry.protected_roles!==true)throw Error('Unknown Claude role model for protected roles: '+model);
 return {model,effort};
}
const {model:MODEL,effort:EFFORT}=defaults(CATALOG);
const READ_ONLY=['Read','Grep','Glob','Bash'];
// Desktop app servers load eagerly into every inheriting subagent.
const APP_SERVERS=['Claude_Browser','ccd_directory','ccd_host','ccd_pr','ccd_session','ccd_session_mgmt',
 'ccd_settings','ccd_sidebar','ccd_turn','ccd_view','ccd_window','terminal','visualize'];
const MARKER='<!-- skill-tree-owned role agent: Skill Tree regenerates this file on update; local edits fail verify -->';
const READ_RULE='Read-only: never edit or create files and never run a command that writes, including git commands that change refs, the index or the working tree.';

const ROLES={
 reviewer:{profile:'reviewer',summary:'independent task and pull request review',
  duty:'Review the complete supplied change against the task, plan and checks. Report each finding with file, line, severity and evidence.'},
 critic:{profile:'critic',summary:'independent critic of a decision-governance answer',
  duty:'Judge the resolver answer in the sealed input. Agree or disagree with a concrete rationale.'},
 resolver:{profile:'resolver',summary:'decision-governance resolver for an in-scope question',
  duty:'Answer the sealed question with one declared option and a concrete rationale.'},
 'final-reviewer':{profile:'final-reviewer',summary:'protected final review before delivery',
  duty:'Perform the mandatory final review of the complete delivery. Ordinary review never replaces this role.'},
 arbiter:{profile:'arbiter',summary:'protected arbiter for resolver and critic disagreement',
  duty:'Decide between the resolver and critic results with one declared option and a concrete rationale.'},
 planner:{profile:'planner',summary:'protected planning of a selected task',
  duty:'Draft the implementation plan for the supplied scope. Bind every acceptance criterion and required check.'},
 worker:{profile:'implementer',summary:'implementation of an admitted task in its worktree',write:true,
  duty:'Implement the admitted task in the recorded worktree. Keep the task scope and run the required checks.'},
 controller:{profile:null,summary:'Full Cycle and queue controller',write:true,
  duty:'Drive the admitted workflow. Launch other roles through Agent with subagent_type skill-tree-<role>.'},
};
const PROTECTED=new Set(['final-reviewer','arbiter','planner']);

// A recorded standing choice changes only the model and effort lines of a profiled role agent.
function normalize(settings){
 if(settings===undefined||settings===null)return {};
 if(typeof settings!=='object'||Array.isArray(settings))throw Error('Invalid Claude role agent settings');
 const models=new Map(CATALOG.models.map(item=>[item.id,item])),efforts=CATALOG.efforts,out={};
 for(const role of Object.keys(settings).sort()){
  const value=settings[role],spec=Object.hasOwn(ROLES,role)?ROLES[role]:undefined;
  if(!spec||spec.profile===null)throw Error('Unsupported Claude role agent setting: '+role);
  if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join()!=='effort,model'
   ||!models.has(value.model)||!efforts.includes(value.effort))
   throw Error('Unknown Claude role model or effort for '+role);
  if(PROTECTED.has(role)&&(models.get(value.model).protected_roles!==true||efforts.indexOf(value.effort)<efforts.indexOf(EFFORT)))
   throw Error('Protected role requires a protected model at the default effort or above: '+role);
  if(value.model!==MODEL||value.effort!==EFFORT)out[role]={model:value.model,effort:value.effort};
 }
 return out;
}
function frontmatter(role,settings={}){
 const spec=ROLES[role];if(!spec)throw Error('Unknown Claude role agent: '+role);
 const chosen=normalize(settings)[role]||{model:MODEL,effort:EFFORT};
 const lines=['---','name: skill-tree-'+role,
  'description: Skill Tree '+spec.summary+'. Use only when a Skill Tree workflow assigns the '+role+' role.'];
 if(spec.write)lines.push('disallowedTools: '+APP_SERVERS.map(server=>'mcp__'+server+'__*').join(', '));
 else lines.push('tools: '+READ_ONLY.join(', '));
 lines.push('model: '+chosen.model,'effort: '+chosen.effort,'---');
 return lines.join('\n');
}
function render(role,settings={}){
 const spec=ROLES[role];
 const body=['You are the Skill Tree '+role+'.',spec.duty,
  'Follow the sealed input from the controller. The input grants no approval, merge, release or publication.',
  ...(spec.write?[]:[READ_RULE]),
  'Return the exact result shape that the controller requested.'];
 return frontmatter(role,settings)+'\n'+MARKER+'\n\n'+body.join('\n')+'\n';
}
function files(agentsPath,settings={}){
 const chosen=normalize(settings);
 return Object.fromEntries(Object.keys(ROLES).map(role=>[path.posix.join(agentsPath,'skill-tree-'+role+'.md'),{role,content:render(role,chosen)}]));
}
module.exports={CATALOG,defaults,normalize,ROLES,PROTECTED,MODEL,EFFORT,READ_ONLY,APP_SERVERS,MARKER,render,files,frontmatter};
