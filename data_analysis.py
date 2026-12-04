"""Bounded deterministic data analysis, not arbitrary execution."""
import csv
import io
import math
import statistics
class DataError(RuntimeError):
    pass

def analyze_csv(text):
    if not isinstance(text,str) or not text.strip() or len(text)>120000:raise DataError("Provide CSV text up to 120,000 characters.")
    try:
        reader=csv.reader(io.StringIO(text),strict=True)
        headers=next(reader)
        if not 1<=len(headers)<=30 or any(not v.strip() or len(v)>100 for v in headers) or len(set(headers))!=len(headers):
            raise DataError("Use 1–30 distinct nonempty headers.")
        cols=[[] for _ in headers]
        missing=[0]*len(headers)
        other=[0]*len(headers)
        count=0
        for row in reader:
            if not row:continue
            count+=1
            if count>2000 or len(row)!=len(headers):raise DataError("CSV must be rectangular with up to 2,000 data rows.")
            for i,v in enumerate(row):
                if not v.strip():
                    missing[i]+=1
                    continue
                try:
                    n=float(v)
                    if not math.isfinite(n) or abs(n)>1e100:raise ValueError()
                    cols[i].append(n)
                except (ValueError,OverflowError):other[i]+=1
        results=[]
        for i,name in enumerate(headers):
            nums=cols[i]
            item={"name":name,"numeric_count":len(nums),"missing_count":missing[i],"nonnumeric_count":other[i]}
            if nums:item.update(sum=math.fsum(nums),mean=statistics.mean(nums),median=statistics.median(nums),min=min(nums),max=max(nums),population_stddev=statistics.pstdev(nums))
            results.append(item)
        return {"rows":count,"columns":results,"note":"Statistics exclude missing and nonnumeric cells."}
    except (csv.Error,StopIteration):raise DataError("Invalid CSV.") from None

def linear_trend(x,y,predict):
    if not all(isinstance(v,list) for v in (x,y,predict)) or not 2<=len(x)==len(y)<=2000 or len(predict)>30:
        raise DataError("Use 2–2,000 paired observations and up to 30 prediction positions.")
    for values in (x,y,predict):
        if any(type(v) not in (int,float) or abs(v)>1e12 or not math.isfinite(v) for v in values):raise DataError("Use finite numeric values within ±1e12.")
    try:
        fit=statistics.linear_regression(x,y)
        r2=statistics.correlation(x,y)**2 if min(y)!=max(y) else None
        points=[{"x":v,"estimate":fit.slope*v+fit.intercept} for v in predict]
        if not all(math.isfinite(v) for v in (fit.slope,fit.intercept,*[p["estimate"] for p in points])):raise ValueError()
        return {"slope":fit.slope,"intercept":fit.intercept,"r_squared":r2,"count":len(x),"predictions":points,"note":"Ordinary least squares; extrapolation is not a guaranteed forecast."}
    except (ValueError,OverflowError,statistics.StatisticsError):raise DataError("A trend needs distinct x values and finite results.") from None
