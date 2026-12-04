"""A tiny allowlisted tool registry. No exec, eval, subprocess or filesystem access."""
import ast
import json
import math
import operator
import statistics
from data_analysis import analyze_csv, linear_trend, grouped_csv, DataError

class ToolError(RuntimeError):
    pass

OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,
     ast.Div:operator.truediv,ast.Mod:operator.mod,ast.FloorDiv:operator.floordiv,
     ast.Pow:operator.pow}
def finite(value):
    if type(value) not in (int,float) or not math.isfinite(value) or abs(value)>1e100:
        raise ToolError("Numbers must be finite and within the supported range.")
    return value

def calculate(expression):
    if not isinstance(expression,str) or len(expression)>256:
        raise ToolError("Enter an arithmetic expression of at most 256 characters.")
    try:
        tree=ast.parse(expression,mode="eval")
        if sum(1 for _ in ast.walk(tree))>80:
            raise ToolError("Expression is too complex.")
        def visit(node):
            if isinstance(node,ast.Constant):
                return finite(node.value)
            if isinstance(node,ast.UnaryOp) and type(node.op) in (ast.UAdd,ast.USub):
                value=visit(node.operand)
                return finite(value if isinstance(node.op,ast.UAdd) else -value)
            if isinstance(node,ast.BinOp) and type(node.op) in OPS:
                left,right=visit(node.left),visit(node.right)
                if isinstance(node.op,ast.Pow) and (abs(right)>12 or abs(left)>1e10):
                    raise ToolError("Exponent exceeds the supported range.")
                return finite(OPS[type(node.op)](left,right))
            raise ToolError("Only numbers and arithmetic operators are supported.")
        return visit(tree.body)
    except (SyntaxError,ZeroDivisionError,ValueError,OverflowError,TypeError,RecursionError):
        raise ToolError("Invalid arithmetic expression.") from None

def summarize(values):
    if not isinstance(values,list) or not 1<=len(values)<=10000:
        raise ToolError("Provide between 1 and 10,000 numbers.")
    nums=[finite(n) for n in values]
    return {"count":len(nums),"sum":math.fsum(nums),"mean":statistics.mean(nums),
            "median":statistics.median(nums),"min":min(nums),"max":max(nums),
            "population_stddev":statistics.pstdev(nums)}

def compare_numbers(left,right):
    if not isinstance(left,list) or not isinstance(right,list) or not left or len(left)!=len(right) or len(left)>10000:
        raise ToolError("Provide two equally sized series of 1 to 10,000 numbers.")
    x=[finite(v) for v in left];y=[finite(v) for v in right]
    changes=[finite(b-a) for a,b in zip(x,y)]
    sx,sy=summarize(x),summarize(y)
    result={"left":sx,"right":sy,"change":summarize(changes)}
    result["correlation"]=statistics.correlation(x,y) if len(x)>1 and sx["population_stddev"] and sy["population_stddev"] else None
    result["total_percent_change"]=finite((sy["sum"]-sx["sum"])/sx["sum"]*100) if sx["sum"] else None
    return result

def _function(name,description,props):
    return {"type":"function","name":name,"description":description,"strict":True,
            "parameters":{"type":"object","properties":props,"required":list(props),
                          "additionalProperties":False}}
LOCAL_TOOLS=[{"type":"namespace","name":"april",
              "description":"Safe local numeric computation, no arbitrary code.",
              "tools":[_function("calculate","Evaluate arithmetic; + - * / ** % // and parentheses.",
                                 {"expression":{"type":"string"}}),
                       _function("summarize_numbers","Compute exact descriptive statistics for provided numeric values.",
                                 {"values":{"type":"array","items":{"type":"number"}}}),
                       _function("compare_numbers","Compare paired numeric series: changes, totals and Pearson correlation where defined.",
                                 {"left":{"type":"array","items":{"type":"number"}},"right":{"type":"array","items":{"type":"number"}}}),
                       _function("analyze_csv","Summarize bounded CSV data and count missing or nonnumeric cells.",{"text":{"type":"string"}}),
                       _function("grouped_csv","Group CSV rows by a named column and compute counts, totals, mean, median and quartiles of a numeric column.",
                                 {k:{"type":"string"} for k in ("text","group_column","value_column")}),
                       _function("linear_trend","Fit least-squares regression to paired observations and estimate specified x positions.",
                                 {k:{"type":"array","items":{"type":"number"}} for k in ("x","y","predict")})]}]

async def execute_tool(call):
    from github_read import execute_github,GITHUB_READ_NAMES
    name,namespace=call.get("name"),call.get("namespace")
    if isinstance(name,str) and name.removeprefix("github.") in GITHUB_READ_NAMES and namespace in (None,"github"):
        return await execute_github(call)
    if namespace not in (None,"april"):
        return {"error":"Unknown tool namespace."}
    if isinstance(name,str):
        name=name.removeprefix("april.")
    try:
        raw=call.get("arguments")
        if not isinstance(raw,str) or len(raw)>200000:
            raise ToolError("Invalid arguments.")
        args=json.loads(raw)
        if not isinstance(args,dict):
            raise ToolError("Invalid arguments.")
        if name=="calculate" and set(args)=={"expression"}:
            return {"value":calculate(args["expression"])}
        if name=="summarize_numbers" and set(args)=={"values"}:
            return summarize(args["values"])
        if name=="compare_numbers" and set(args)=={"left","right"}:
            return compare_numbers(args["left"],args["right"])
        if name=="analyze_csv" and set(args)=={"text"}:
            return analyze_csv(args["text"])
        if name=="grouped_csv" and set(args)=={"text","group_column","value_column"}:
            return grouped_csv(args["text"],args["group_column"],args["value_column"])
        if name=="linear_trend" and set(args)=={"x","y","predict"}:
            return linear_trend(args["x"],args["y"],args["predict"])
        return {"error":"Unknown tool or arguments."}
    except (ToolError,DataError,ValueError,TypeError,OverflowError,RecursionError) as exc:
        return {"error":str(exc) if isinstance(exc,(ToolError,DataError)) else "Invalid tool arguments."}
