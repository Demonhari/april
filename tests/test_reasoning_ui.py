import json
import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"),"Node is unavailable")
class ReasoningPickerTests(unittest.TestCase):
    def test_model_switch_removes_unsupported_effort_without_aliasing(self):
        source=Path(__file__).resolve().parents[1].joinpath("reasoning_ui.js").read_text()
        setup=r'''
const vm=require('vm'), assert=require('assert');
const picker={value:'max',children:[],parentElement:{append(){}},replaceChildren(){this.children=[];},append(x){this.children.push(x);}};
const model={value:'first',addEventListener(name,fn){this.change=fn;}};
const state={connected:true,busy:false,models:[{slug:'first',reasoning_levels:['low','max','ultra']},{slug:'second',reasoning_levels:['low']},{slug:'unknown'}]};
const context={window:{},state,localBusy:false,paintModels(){},paintControls(){},document:{getElementById(id){return id==='effort'?picker:id==='model'?model:null;},createElement(){return {setAttribute(){}};}}};
vm.createContext(context);
'''
        checks=r'''
assert.deepStrictEqual(picker.children.map(x=>x.value),['auto','low','max']);assert.strictEqual(picker.value,'max');
model.value='second';model.change();assert.strictEqual(picker.value,'auto');assert(!picker.children.some(x=>x.value==='max'));
model.value='unknown';model.change();assert.strictEqual(picker.disabled,true);assert.strictEqual(picker.children.length,1);
state.busy=true;model.value='first';context.paintControls();assert.strictEqual(picker.disabled,true);
assert(!context.window.APRILReasoningCapabilities.available({reasoning_levels:['ultra']}).length);
'''
        result=subprocess.run([shutil.which("node"),"-e",setup+"vm.runInContext("+json.dumps(source)+",context);"+checks],text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
