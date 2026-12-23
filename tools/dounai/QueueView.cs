using System;
using System.Collections;
using System.Collections.Generic;

// This projection never changes canonical queue records or archive files.
static class QueueView {
    public static bool IsArchived(Dictionary<string,object> row) {
        object state;
        return row.TryGetValue("state",out state) && Convert.ToString(state)=="completed";
    }
    public static List<Dictionary<string,object>> Select(IEnumerable source,bool history) {
        var result=new List<Dictionary<string,object>>();
        foreach(Dictionary<string,object> row in source)
            if(IsArchived(row)==history) result.Add(row);
        return result;
    }
}
