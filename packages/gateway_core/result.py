class Result:
    pass


class Ok(Result):
    def __init__(self , value):
            self.value = value

    def __repr__(self):
            return f"Ok({self.value})"

class Err(Result):
    def __init__(self , error):
            self.error = error
        
    def __repr__(self):
            return f"Err({self.error})"